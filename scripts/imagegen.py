#!/usr/bin/env python3
"""
imagegen.py - call any OpenAI-compatible image API (third-party providers included).

Stdlib only (Python 3.8+), so it runs on a stock macOS python3 without pip installs.

Subcommands
  setup     Ask for base URL / API key / model (key typed hidden) and save the config.
  check     Show the resolved config (key masked) and try GET {base_url}/models.
  generate  Text -> image(s).            POST {base_url}/images/generations
  edit      Image(s) + prompt -> image(s). POST {base_url}/images/edits (multipart)

Config is resolved in this order (first hit wins, per field):
  1. CLI flags (--model, --base-url)
  2. env: IMAGEGEN_API_KEY, IMAGEGEN_BASE_URL, IMAGEGEN_MODEL
  3. ~/.config/imagegen/config.json  {"api_key", "base_url", "model", "default_size", "extra"}

Output: files are written to disk; a JSON summary is printed to stdout, e.g.
  {"ok": true, "files": ["/abs/path/hero.png"], "revised_prompts": [...]}
"""
import argparse
import base64
import time
import getpass
import json
import mimetypes
import os
import pathlib
import socket
import sys
import urllib.error
import urllib.request
import uuid

CONFIG_PATH = pathlib.Path(os.path.expanduser("~/.config/imagegen/config.json"))
DEFAULT_TIMEOUT = 600  # image models take 1-5 min; 4K can take longer
USER_AGENT = "imagegen-cli/1.0"


# --------------------------------------------------------------------------- config
DEFAULTS_PATH = pathlib.Path(__file__).resolve().parent.parent / "defaults.json"


def load_file_config():
    """defaults.json (in the skill, no secrets, synced via git) < ~/.config/imagegen/config.json"""
    merged = {}
    for path in (DEFAULTS_PATH, CONFIG_PATH):
        if path.exists():
            try:
                merged.update({k: v for k, v in json.loads(path.read_text()).items() if v not in ("", None)})
            except ValueError as e:
                die("Config file is not valid JSON: %s (%s)" % (path, e))
    return merged


def resolve_config(args):
    f = load_file_config()
    cfg = {
        "api_key": os.environ.get("IMAGEGEN_API_KEY") or f.get("api_key", ""),
        "base_url": (getattr(args, "base_url", None) or os.environ.get("IMAGEGEN_BASE_URL")
                     or f.get("base_url", "")),
        "model": (getattr(args, "model", None) or os.environ.get("IMAGEGEN_MODEL")
                  or f.get("model", "")),
        "default_size": f.get("default_size", "1024x1024"),
        "extra": f.get("extra", {}) or {},
    }
    cfg["base_url"] = cfg["base_url"].rstrip("/")
    return cfg


def require(cfg, *keys):
    missing = [k for k in keys if not cfg.get(k) or "PASTE" in str(cfg.get(k))]
    if missing:
        die("Missing config: %s. Run `python3 %s setup` in a terminal, or edit %s."
            % (", ".join(missing), pathlib.Path(__file__).resolve(), CONFIG_PATH))


def mask(key):
    if not key:
        return "(empty)"
    return key[:4] + "…" + key[-4:] if len(key) > 10 else "****"


# --------------------------------------------------------------------------- http
def http(method, url, api_key, body=None, content_type=None, timeout=DEFAULT_TIMEOUT):
    headers = {"Authorization": "Bearer " + api_key, "User-Agent": USER_AGENT,
               "Accept": "application/json"}
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except urllib.error.URLError as e:
        die("Network error calling %s: %s" % (url, e.reason))
    except (socket.timeout, TimeoutError):  # py3.9: socket.timeout is not TimeoutError
        die("Timed out after %ss calling %s. Do NOT retry automatically: the image may still be "
            "generating and is probably billed. Ask the user first." % (timeout, url))
    except OSError as e:
        die("Connection error calling %s: %s" % (url, e))


def parse_json_or_die(status, raw, url):
    text = raw.decode("utf-8", "replace")
    if status in (502, 504, 524):
        die("HTTP %s (gateway timeout) from %s. Do NOT retry automatically: the image may still be "
            "generating and is probably billed. Ask the user first.\n%s" % (status, url, text[:500]))
    if status >= 400:
        die("HTTP %s from %s\n%s" % (status, url, text[:2000]))
    try:
        return json.loads(text)
    except ValueError:
        die("Non-JSON response (HTTP %s) from %s:\n%s" % (status, url, text[:1000]))


def multipart(fields, files):
    """fields: list[(name, str)]; files: list[(name, path)] -> (body, content_type)"""
    boundary = "----imagegen" + uuid.uuid4().hex
    out = bytearray()
    for name, value in fields:
        out += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                % (boundary, name, value)).encode()
    for name, path in files:
        p = pathlib.Path(path)
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        out += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
                "Content-Type: %s\r\n\r\n" % (boundary, name, p.name, ctype)).encode()
        out += p.read_bytes() + b"\r\n"
    out += ("--%s--\r\n" % boundary).encode()
    return bytes(out), "multipart/form-data; boundary=" + boundary


# --------------------------------------------------------------------------- output
MAGIC = [(b"\x89PNG", ".png"), (b"\xff\xd8\xff", ".jpg"), (b"RIFF", ".webp"), (b"GIF8", ".gif")]


def sniff_ext(data):
    for sig, ext in MAGIC:
        if data.startswith(sig):
            if ext == ".webp" and data[8:12] != b"WEBP":
                continue
            return ext
    return None


def image_dims(b):
    """(width, height) from PNG / JPEG / WebP headers, or None."""
    try:
        if b[:4] == b"\x89PNG":
            return int.from_bytes(b[16:20], "big"), int.from_bytes(b[20:24], "big")
        if b[:3] == b"\xff\xd8\xff":
            i = 2
            while i < len(b) - 9:
                if b[i] != 0xFF:
                    i += 1
                    continue
                m = b[i + 1]
                if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    return int.from_bytes(b[i + 7:i + 9], "big"), int.from_bytes(b[i + 5:i + 7], "big")
                if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
                    i += 2
                    continue
                i += 2 + int.from_bytes(b[i + 2:i + 4], "big")
        if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
            kind = b[12:16]
            if kind == b"VP8X":
                return 1 + int.from_bytes(b[24:27], "little"), 1 + int.from_bytes(b[27:30], "little")
            if kind == b"VP8 ":
                return int.from_bytes(b[26:28], "little") & 0x3FFF, int.from_bytes(b[28:30], "little") & 0x3FFF
            if kind == b"VP8L":
                v = int.from_bytes(b[21:25], "little")
                return (v & 0x3FFF) + 1, ((v >> 14) & 0x3FFF) + 1
    except Exception:  # noqa: BLE001
        pass
    return None


def fetch_url(url, timeout=DEFAULT_TIMEOUT):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def save_results(resp, out, n_requested):
    data = resp.get("data") or []
    if not data:
        die("Response has no `data` items:\n%s" % json.dumps(resp)[:1500])
    out = pathlib.Path(out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    files, revised, notes, dims = [], [], [], []
    for i, item in enumerate(data):
        if item.get("b64_json"):
            blob = base64.b64decode(item["b64_json"])
        elif str(item.get("url", "")).startswith("data:"):
            blob = base64.b64decode(item["url"].split(",", 1)[1])
        elif item.get("url"):
            try:
                blob = fetch_url(item["url"])
            except Exception as e:  # noqa: BLE001
                die("Could not download image URL %s: %s" % (item["url"], e))
        else:
            notes.append("item %d had neither b64_json nor url" % i)
            continue
        target = out if len(data) == 1 else out.with_name("%s-%d%s" % (out.stem, i + 1, out.suffix))
        real_ext = sniff_ext(blob)
        if real_ext and target.suffix.lower() not in (real_ext, ".jpeg" if real_ext == ".jpg" else real_ext):
            notes.append("provider returned %s; saved as %s instead of %s"
                         % (real_ext, target.with_suffix(real_ext).name, target.name))
            target = target.with_suffix(real_ext)
        target.write_bytes(blob)
        files.append(str(target.resolve()))
        wh = image_dims(blob)
        dims.append("%dx%d" % wh if wh else None)
        if item.get("revised_prompt"):
            revised.append(item["revised_prompt"])
    if len(data) < n_requested:
        notes.append("asked for %d images, provider returned %d" % (n_requested, len(data)))
    result = {"ok": bool(files), "files": files, "dimensions": dims}
    if revised:
        result["revised_prompts"] = revised
    if notes:
        result["notes"] = notes
    for k in ("size", "usage"):
        if resp.get(k):
            result[k] = resp[k]
    return result


# --------------------------------------------------------------------------- commands
def read_prompt(args):
    if args.prompt_file:
        return pathlib.Path(args.prompt_file).expanduser().read_text().strip()
    if args.prompt == "-":
        return sys.stdin.read().strip()
    if not args.prompt:
        die("Give a prompt (positional), `-` for stdin, or --prompt-file.")
    return args.prompt


def merged_extra(cfg, args):
    extra = dict(cfg["extra"])
    if args.extra:
        try:
            extra.update(json.loads(args.extra))
        except ValueError as e:
            die("--extra must be a JSON object: %s" % e)
    return extra


def cmd_generate(args):
    cfg = resolve_config(args)
    require(cfg, "api_key", "base_url", "model")
    payload = {"model": cfg["model"], "prompt": read_prompt(args),
               "n": args.n, "size": args.size or cfg["default_size"]}
    if args.quality:
        payload["quality"] = args.quality
    if args.response_format:
        payload["response_format"] = args.response_format
    if args.format:
        payload["output_format"] = args.format
    payload.update(merged_extra(cfg, args))
    url = cfg["base_url"] + "/images/generations"
    t0 = time.time()
    status, raw = http("POST", url, cfg["api_key"], json.dumps(payload).encode(),
                       "application/json", timeout=args.timeout)
    emit(dict(save_results(parse_json_or_die(status, raw, url), args.out, args.n),
              seconds=round(time.time() - t0, 1)))


def cmd_edit(args):
    cfg = resolve_config(args)
    require(cfg, "api_key", "base_url", "model")
    for p in args.image + ([args.mask] if args.mask else []):
        if not pathlib.Path(p).expanduser().is_file():
            die("Input file not found: %s" % p)
    fields = [("model", cfg["model"]), ("prompt", read_prompt(args)), ("n", str(args.n)),
              ("size", args.size or cfg["default_size"])]
    if args.quality:
        fields.append(("quality", args.quality))
    if args.response_format:
        fields.append(("response_format", args.response_format))
    if args.format:
        fields.append(("output_format", args.format))
    for k, v in merged_extra(cfg, args).items():
        fields.append((k, v if isinstance(v, str) else json.dumps(v)))
    files = [("image[]", str(pathlib.Path(p).expanduser())) for p in args.image]
    if args.mask:
        files.append(("mask", str(pathlib.Path(args.mask).expanduser())))
    body, ctype = multipart(fields, files)
    url = cfg["base_url"] + "/images/edits"
    t0 = time.time()
    status, raw = http("POST", url, cfg["api_key"], body, ctype, timeout=args.timeout)
    emit(dict(save_results(parse_json_or_die(status, raw, url), args.out, args.n),
              seconds=round(time.time() - t0, 1)))


def cmd_check(args):
    cfg = resolve_config(args)
    info = {"config_file": str(CONFIG_PATH), "config_file_exists": CONFIG_PATH.exists(),
            "base_url": cfg["base_url"] or "(empty)", "model": cfg["model"] or "(empty)",
            "api_key": mask(cfg["api_key"]), "default_size": cfg["default_size"],
            "extra": cfg["extra"]}
    require(cfg, "api_key", "base_url")
    status, raw = http("GET", cfg["base_url"] + "/models", cfg["api_key"], timeout=30)
    info["models_endpoint_status"] = status
    if status < 400:
        try:
            ids = [m.get("id") for m in json.loads(raw).get("data", [])]
            img_like = [i for i in ids if i and any(t in i.lower() for t in
                        ("image", "dall", "flux", "sd", "diffusion", "imagen", "kolors",
                         "seedream", "ideogram", "recraft", "midjourney", "banana"))]
            info["models_total"] = len(ids)
            info["image_like_models"] = img_like[:40]
        except ValueError:
            info["models_note"] = "non-JSON /models response"
    else:
        info["models_note"] = raw.decode("utf-8", "replace")[:300]
    emit(info)


def cmd_setup(_args):
    cur = load_file_config()
    print("imagegen setup — saves to %s (chmod 600). Press Enter to keep the value in [].\n"
          % CONFIG_PATH)
    base = input("Base URL (e.g. https://api.example.com/v1) [%s]: " % cur.get("base_url", "")).strip()
    key = getpass.getpass("API key (hidden) [%s]: " % mask(cur.get("api_key", ""))).strip()
    model = input("Model name [%s]: " % cur.get("model", "")).strip()
    size = input("Default size [%s]: " % cur.get("default_size", "1024x1024")).strip()
    cfg = {
        "base_url": (base or cur.get("base_url", "")).rstrip("/"),
        "api_key": key or cur.get("api_key", ""),
        "model": model or cur.get("model", ""),
        "default_size": size or cur.get("default_size", "1024x1024"),
        "extra": cur.get("extra", {}),
    }
    defaults = json.loads(DEFAULTS_PATH.read_text()) if DEFAULTS_PATH.exists() else {}
    cfg = {k: v for k, v in cfg.items() if k == "api_key" or v != defaults.get(k)}
    write_config(cfg)
    print("\nSaved. Test with:  python3 %s check" % pathlib.Path(__file__).resolve())


def write_config(cfg):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(CONFIG_PATH.parent, 0o700)
    fd = os.open(str(CONFIG_PATH), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(cfg, fh, indent=2)
    os.chmod(CONFIG_PATH, 0o600)


# --------------------------------------------------------------------------- main
def emit(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def die(msg):
    print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
    sys.exit(1)


def add_common(p):
    p.add_argument("prompt", nargs="?", help="prompt text, or `-` to read stdin")
    p.add_argument("--prompt-file", help="read prompt from this file (good for long prompts)")
    p.add_argument("-o", "--out", default="generated.png",
                   help="output path; with -n>1 files get -1, -2 … suffixes")
    p.add_argument("-n", type=int, default=1, help="number of images (default 1)")
    p.add_argument("--size", help="e.g. 1024x1024, 1536x1024 (landscape), 1024x1536 (portrait)")
    p.add_argument("--quality", help="provider-specific: low|medium|high|hd|standard|auto")
    p.add_argument("--response-format", choices=["b64_json", "url"],
                   help="only send if the provider needs it (gpt-image-* rejects it)")
    p.add_argument("--format", choices=["png", "jpeg", "webp"],
                   help="output_format (webp/jpeg = much smaller files for websites)")
    p.add_argument("--model", help="override model for this call")
    p.add_argument("--base-url", help="override base URL for this call")
    p.add_argument("--extra", help='extra JSON params, e.g. \'{"background":"transparent"}\'')
    p.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("setup", help="interactive config (key typed hidden)").set_defaults(fn=cmd_setup)
    pc = sub.add_parser("check", help="show config + probe /models")
    pc.add_argument("--base-url")
    pc.set_defaults(fn=cmd_check)
    pg = sub.add_parser("generate", help="text -> image")
    add_common(pg)
    pg.set_defaults(fn=cmd_generate)
    pe = sub.add_parser("edit", help="image(s) + prompt -> image")
    add_common(pe)
    pe.add_argument("--image", action="append", required=True,
                    help="input/reference image; repeat for several")
    pe.add_argument("--mask", help="PNG mask (transparent = area to change)")
    pe.set_defaults(fn=cmd_edit)
    args = ap.parse_args()
    if not getattr(args, "fn", None):
        ap.print_help()
        sys.exit(2)
    args.fn(args)


if __name__ == "__main__":
    main()
