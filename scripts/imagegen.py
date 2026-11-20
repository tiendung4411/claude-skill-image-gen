#!/usr/bin/env python3
"""
imagegen.py - generate / edit images through one or more image API providers.

Stdlib only (Python 3.8+), so it runs on a stock macOS python3 without pip installs.

Provider types
  openai  OpenAI-compatible, synchronous:  POST /images/generations, POST /images/edits (multipart)
  task    Async task API:  POST /images -> task_id, poll GET /generation-tasks/<id>,
          download outputs[].url with the Authorization header (e.g. xpiki)

Subcommands
  setup     Save the API key for a provider (typed hidden).   setup [--provider NAME]
  check     Show resolved config (keys masked) + probe the provider.
  generate  Text -> image(s).
  edit      Image(s) + prompt -> image(s).
  task      (task providers) resume a task by id: poll + download. Use after a timeout.

Config layers (later wins):
  1. defaults.json next to this skill (no secrets, versioned in git):
       {"default_provider": "...", "providers": {"<name>": {"type", "base_url", "model", ...}}}
  2. ~/.config/imagegen/config.json (chmod 600, per machine):
       {"keys": {"<name>": "sk-..."}, "default_provider": optional, "providers": optional overrides}
  3. env: IMAGEGEN_PROVIDER, IMAGEGEN_API_KEY_<NAME>, IMAGEGEN_API_KEY (selected provider),
          IMAGEGEN_BASE_URL, IMAGEGEN_MODEL, IMAGEGEN_TYPE
  4. CLI flags: --provider, --model, --base-url

Output: files are written to disk; a JSON summary is printed to stdout, e.g.
  {"ok": true, "provider": "apithat", "model": "...", "files": [...], "dimensions": ["1672x941"]}
"""
import argparse
import base64
import getpass
import json
import math
import mimetypes
import os
import pathlib
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

CONFIG_PATH = pathlib.Path(os.path.expanduser("~/.config/imagegen/config.json"))
DEFAULTS_PATH = pathlib.Path(__file__).resolve().parent.parent / "defaults.json"
DEFAULT_TIMEOUT = 600  # image models take 1-5 min; 4K can take longer
USER_AGENT = "imagegen-cli/2.0"
SCRIPT = "python3 ~/.claude/skills/image-gen/scripts/imagegen.py"
NO_RETRY = ("Do NOT retry automatically: the image may still be generating and is probably "
            "billed. Ask the user first.")


# =========================================================================== config
def _read_json(path):
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except ValueError as e:
        die("Config file is not valid JSON: %s (%s)" % (path, e))


def load_layers():
    d, c = _read_json(DEFAULTS_PATH), _read_json(CONFIG_PATH)
    providers = {k: dict(v) for k, v in (d.get("providers") or {}).items()}
    for name, over in (c.get("providers") or {}).items():
        providers.setdefault(name, {}).update(over)
    keys = dict(c.get("keys") or {})
    default = c.get("default_provider") or d.get("default_provider") or (sorted(providers) or ["default"])[0]
    if c.get("api_key") and default not in keys:  # legacy flat config -> default provider
        keys[default] = c["api_key"]
    return {"providers": providers, "keys": keys, "default_provider": default}


def resolve_config(args):
    layers = load_layers()
    name = getattr(args, "provider", None) or os.environ.get("IMAGEGEN_PROVIDER") or layers["default_provider"]
    if name not in layers["providers"] and not os.environ.get("IMAGEGEN_BASE_URL"):
        die("Unknown provider %r. Known: %s" % (name, ", ".join(sorted(layers["providers"])) or "(none)"))
    p = dict(layers["providers"].get(name, {}))
    cfg = {
        "provider": name,
        "type": os.environ.get("IMAGEGEN_TYPE") or p.get("type", "openai"),
        "api_key": (os.environ.get("IMAGEGEN_API_KEY_" + name.upper().replace("-", "_"))
                    or os.environ.get("IMAGEGEN_API_KEY") or layers["keys"].get(name, "")),
        "base_url": (getattr(args, "base_url", None) or os.environ.get("IMAGEGEN_BASE_URL")
                     or p.get("base_url", "")).rstrip("/"),
        "model": getattr(args, "model", None) or os.environ.get("IMAGEGEN_MODEL") or p.get("model", ""),
        "default_size": p.get("default_size", "1024x1024"),
        "extra": p.get("extra") or {},
        "models": p.get("models") or [],
        "poll_interval": float(p.get("poll_interval", 3)),
    }
    return cfg


def require(cfg, *keys):
    missing = [k for k in keys if not cfg.get(k) or "PASTE" in str(cfg.get(k))]
    if missing:
        die("Missing config for provider %r: %s. Ask the user to run `%s setup --provider %s` "
            "in their terminal." % (cfg["provider"], ", ".join(missing), SCRIPT, cfg["provider"]))


def mask(key):
    if not key:
        return "(empty)"
    return key[:4] + "…" + key[-4:] if len(key) > 10 else "****"


# =========================================================================== http
def http(method, url, api_key, body=None, content_type=None, timeout=DEFAULT_TIMEOUT, fatal=True):
    """Returns (status, bytes). Network failures die (fatal) or return (0, b"<reason>")."""
    headers = {"Authorization": "Bearer " + api_key, "User-Agent": USER_AGENT, "Accept": "*/*"}
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (socket.timeout, TimeoutError) as e:  # py3.9: socket.timeout is not TimeoutError
        if fatal:
            die("Timed out after %ss calling %s. %s" % (timeout, url, NO_RETRY))
        return 0, str(e).encode()
    except urllib.error.URLError as e:
        if fatal:
            die("Network error calling %s: %s" % (url, e.reason))
        return 0, str(e.reason).encode()
    except OSError as e:
        if fatal:
            die("Connection error calling %s: %s" % (url, e))
        return 0, str(e).encode()


def parse_json_or_die(status, raw, url):
    text = raw.decode("utf-8", "replace")
    if status in (502, 504, 524):
        die("HTTP %s (gateway timeout) from %s. %s\n%s" % (status, url, NO_RETRY, text[:500]))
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


# =========================================================================== image files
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


def target_path(out, index, total):
    out = pathlib.Path(out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    return out if total == 1 else out.with_name("%s-%d%s" % (out.stem, index + 1, out.suffix))


def write_image(blob, target, notes):
    """Write blob, fixing the extension to the real format. Returns (abs_path, 'WxH'|None)."""
    real_ext = sniff_ext(blob)
    if real_ext and target.suffix.lower() not in (real_ext, ".jpeg" if real_ext == ".jpg" else real_ext):
        notes.append("provider returned %s; saved as %s instead of %s"
                     % (real_ext, target.with_suffix(real_ext).name, target.name))
        target = target.with_suffix(real_ext)
    target.write_bytes(blob)
    wh = image_dims(blob)
    return str(target.resolve()), ("%dx%d" % wh if wh else None)


def fetch_plain(url, timeout=DEFAULT_TIMEOUT):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def to_reference(path_or_url):
    """Local file -> data URL; http(s)/data URLs pass through."""
    s = str(path_or_url)
    if s.startswith(("http://", "https://", "data:")):
        return s
    p = pathlib.Path(s).expanduser()
    if not p.is_file():
        die("Input file not found: %s" % s)
    ctype = mimetypes.guess_type(p.name)[0] or "image/png"
    return "data:%s;base64,%s" % (ctype, base64.b64encode(p.read_bytes()).decode())


def aspect_from_size(size):
    try:
        w, h = [int(x) for x in size.lower().split("x")]
        g = math.gcd(w, h)
        return "%d:%d" % (w // g, h // g)
    except (ValueError, AttributeError):
        die("--size must look like 1536x1024, got %r" % size)


# =========================================================================== backend: openai
def openai_save(resp, out, n_requested):
    data = resp.get("data") or []
    if not data:
        die("Response has no `data` items:\n%s" % json.dumps(resp)[:1500])
    files, dims, revised, notes = [], [], [], []
    for i, item in enumerate(data):
        if item.get("b64_json"):
            blob = base64.b64decode(item["b64_json"])
        elif str(item.get("url", "")).startswith("data:"):
            blob = base64.b64decode(item["url"].split(",", 1)[1])
        elif item.get("url"):
            try:
                blob = fetch_plain(item["url"])
            except Exception as e:  # noqa: BLE001
                die("Could not download image URL %s: %s" % (item["url"], e))
        else:
            notes.append("item %d had neither b64_json nor url" % i)
            continue
        f, wh = write_image(blob, target_path(out, i, len(data)), notes)
        files.append(f)
        dims.append(wh)
        if item.get("revised_prompt"):
            revised.append(item["revised_prompt"])
    if len(data) < n_requested:
        notes.append("asked for %d images, provider returned %d" % (n_requested, len(data)))
    result = {"ok": bool(files), "files": files, "dimensions": dims}
    if revised:
        result["revised_prompts"] = revised
    if notes:
        result["notes"] = notes
    if resp.get("usage"):
        result["usage"] = resp["usage"]
    return result


def openai_generate(cfg, args, prompt):
    payload = {"model": cfg["model"], "prompt": prompt, "n": args.n,
               "size": args.size or cfg["default_size"]}
    if args.quality:
        payload["quality"] = args.quality
    if args.response_format:
        payload["response_format"] = args.response_format
    if args.format:
        payload["output_format"] = args.format
    payload.update(merged_extra(cfg, args))
    url = cfg["base_url"] + "/images/generations"
    status, raw = http("POST", url, cfg["api_key"], json.dumps(payload).encode(),
                       "application/json", timeout=args.timeout)
    return openai_save(parse_json_or_die(status, raw, url), args.out, args.n)


def openai_edit(cfg, args, prompt):
    for p in args.image + ([args.mask] if args.mask else []):
        if not pathlib.Path(p).expanduser().is_file():
            die("Input file not found: %s" % p)
    fields = [("model", cfg["model"]), ("prompt", prompt), ("n", str(args.n)),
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
    status, raw = http("POST", url, cfg["api_key"], body, ctype, timeout=args.timeout)
    return openai_save(parse_json_or_die(status, raw, url), args.out, args.n)


# =========================================================================== backend: task
RATE_LIMIT_RETRIES = 3
RATE_LIMIT_WAIT = 8


def origin(base_url):
    u = urllib.parse.urlsplit(base_url)
    return "%s://%s" % (u.scheme, u.netloc)


def task_submit(cfg, payload):
    url = cfg["base_url"] + "/images"
    status, raw = http("POST", url, cfg["api_key"], json.dumps(payload).encode(),
                       "application/json", timeout=120)
    d = parse_json_or_die(status, raw, url)
    tid = d.get("task_id") or d.get("id")
    if not tid:
        die("Provider did not return a task_id:\n%s" % json.dumps(d)[:1000])
    return tid


def task_wait(cfg, tid, deadline):
    """Poll until a terminal status. Transient poll errors are tolerated (polling is free)."""
    url = cfg["base_url"] + "/generation-tasks/" + tid
    errors = 0
    while True:
        status, raw = http("GET", url, cfg["api_key"], timeout=60, fatal=False)
        if status == 200:
            errors = 0
            try:
                d = json.loads(raw)
            except ValueError:
                d = {}
            st = str(d.get("status", "")).lower()
            if st in ("succeeded", "success", "completed", "failed", "error", "canceled", "cancelled", "expired"):
                return d
        elif 400 <= status < 500 and status != 429:
            die("HTTP %s polling task %s: %s" % (status, tid, raw.decode("utf-8", "replace")[:500]))
        else:
            errors += 1
            if errors >= 10:
                die("Lost contact with the provider while polling task %s (%s). The image may still "
                    "finish: resume later with `%s task %s --provider %s -o <path>`. Do NOT submit again."
                    % (tid, raw.decode("utf-8", "replace")[:200], SCRIPT, tid, cfg["provider"]))
        if time.time() > deadline:
            die("Task %s still not finished after the timeout. It is probably still generating and "
                "billed. Resume with `%s task %s --provider %s -o <path>` instead of generating again."
                % (tid, SCRIPT, tid, cfg["provider"]))
        time.sleep(cfg["poll_interval"])


def is_rate_limited(task):
    blob = json.dumps(task.get("error") or task.get("failure") or task).lower()
    return "rate_limit" in blob or "rate limited" in blob


def task_download(cfg, task, out, index_offset, total, notes):
    files, dims = [], []
    outputs = [o for o in (task.get("outputs") or []) if o.get("url")]
    if not outputs:
        die("Task %s succeeded but has no outputs:\n%s" % (task.get("task_id"), json.dumps(task)[:1000]))
    for j, o in enumerate(outputs):
        u = o["url"]
        if u.startswith("data:"):
            blob = base64.b64decode(u.split(",", 1)[1])
        else:
            full = u if u.startswith("http") else origin(cfg["base_url"]) + u
            status, blob = http("GET", full, cfg["api_key"], timeout=300)
            if status != 200:
                die("HTTP %s downloading %s: %s" % (status, full, blob[:300]))
        k = index_offset + j
        f, wh = write_image(blob, target_path(out, k, max(total, index_offset + len(outputs))), notes)
        files.append(f)
        dims.append(wh)
    return files, dims


def task_run_one(cfg, payload, args, deadline, index, total, notes):
    for attempt in range(1, RATE_LIMIT_RETRIES + 1):
        tid = task_submit(cfg, payload)
        task = task_wait(cfg, tid, deadline)
        st = str(task.get("status", "")).lower()
        if st in ("succeeded", "success", "completed"):
            files, dims = task_download(cfg, task, args.out, index, total, notes)
            return tid, files, dims, task.get("final_credit")
        # upstream_rate_limited fails immediately and is not queued -> safe to resubmit
        if is_rate_limited(task) and attempt < RATE_LIMIT_RETRIES:
            notes.append("task %s rate-limited upstream; resubmitted after %ss" % (tid, RATE_LIMIT_WAIT))
            time.sleep(RATE_LIMIT_WAIT)
            continue
        die("Task %s ended with status=%s: %s"
            % (tid, st, json.dumps(task.get("error") or task)[:800]))
    die("unreachable")


def task_job(cfg, args, prompt, references=None):
    if getattr(args, "mask", None):
        die("Provider %r does not support masks. Describe the area to change in the prompt instead."
            % cfg["provider"])
    payload = {"model": cfg["model"], "prompt": prompt}
    if args.aspect_ratio:
        payload["aspect_ratio"] = args.aspect_ratio
    elif args.size:
        payload["aspect_ratio"] = aspect_from_size(args.size)
    if args.resolution:
        payload["resolution"] = args.resolution
    if references:
        payload["references"] = references
    payload.update(merged_extra(cfg, args))
    notes = []
    for flag in ("quality", "format", "response_format"):
        if getattr(args, flag, None):
            notes.append("--%s is not supported by provider %r and was ignored"
                         % (flag.replace("_", "-"), cfg["provider"]))
    deadline = time.time() + args.timeout
    files, dims, tids, credits = [], [], [], []
    for i in range(args.n):  # provider has no `n`; run sequentially (parallel hits rate limits)
        tid, f, d, credit = task_run_one(cfg, payload, args, deadline, len(files), args.n, notes)
        tids.append(tid)
        files += f
        dims += d
        if credit is not None:
            credits.append(credit)
    result = {"ok": bool(files), "files": files, "dimensions": dims, "task_ids": tids}
    if payload.get("aspect_ratio"):
        result["aspect_ratio"] = payload["aspect_ratio"]
    if credits:
        result["credits"] = credits
    if notes:
        result["notes"] = notes
    return result


# =========================================================================== commands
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


def finish(cfg, result, t0):
    head = {"ok": result.pop("ok"), "provider": cfg["provider"], "model": cfg["model"]}
    head.update(result)
    head["seconds"] = round(time.time() - t0, 1)
    emit(head)


def cmd_generate(args):
    cfg = resolve_config(args)
    require(cfg, "api_key", "base_url", "model")
    prompt, t0 = read_prompt(args), time.time()
    if cfg["type"] == "task":
        finish(cfg, task_job(cfg, args, prompt), t0)
    else:
        finish(cfg, openai_generate(cfg, args, prompt), t0)


def cmd_edit(args):
    cfg = resolve_config(args)
    require(cfg, "api_key", "base_url", "model")
    prompt, t0 = read_prompt(args), time.time()
    if cfg["type"] == "task":
        finish(cfg, task_job(cfg, args, prompt, [to_reference(p) for p in args.image]), t0)
    else:
        finish(cfg, openai_edit(cfg, args, prompt), t0)


def cmd_task(args):
    cfg = resolve_config(args)
    require(cfg, "api_key", "base_url")
    if cfg["type"] != "task":
        die("Provider %r is not a task-based provider." % cfg["provider"])
    t0, notes = time.time(), []
    task = task_wait(cfg, args.task_id, time.time() + args.timeout)
    st = str(task.get("status", "")).lower()
    if st not in ("succeeded", "success", "completed"):
        die("Task %s ended with status=%s: %s" % (args.task_id, st, json.dumps(task.get("error") or task)[:800]))
    files, dims = task_download(cfg, task, args.out, 0, 1, notes)
    res = {"ok": True, "files": files, "dimensions": dims, "task_ids": [args.task_id]}
    if notes:
        res["notes"] = notes
    cfg["model"] = task.get("model", cfg["model"])
    finish(cfg, res, t0)


def cmd_check(args):
    layers = load_layers()
    names = [args.provider] if args.provider else sorted(layers["providers"])
    report = {"config_file": str(CONFIG_PATH), "default_provider": layers["default_provider"], "providers": {}}
    for name in names:
        ns = argparse.Namespace(provider=name, model=None, base_url=None)
        cfg = resolve_config(ns)
        info = {"type": cfg["type"], "base_url": cfg["base_url"], "default_model": cfg["model"],
                "api_key": mask(cfg["api_key"])}
        if cfg["models"]:
            info["known_models"] = cfg["models"]
        if cfg["api_key"] and cfg["base_url"]:
            status, raw = http("GET", cfg["base_url"] + "/models", cfg["api_key"], timeout=30, fatal=False)
            info["reachable"] = 200 <= status < 300
            info["models_endpoint_status"] = status
            if status == 200:
                try:
                    ids = [m.get("id") for m in json.loads(raw).get("data", [])]
                    img = [i for i in ids if i and any(t in i.lower() for t in (
                        "image", "dall", "flux", "diffusion", "imagen", "kolors", "seedream",
                        "ideogram", "recraft", "midjourney", "banana"))]
                    if img:
                        info["image_models_from_api"] = img[:40]
                except ValueError:
                    pass
            elif status in (401, 403):
                info["note"] = "key rejected"
        else:
            info["note"] = "no API key on this machine — run `%s setup --provider %s`" % (SCRIPT, name)
        report["providers"][name] = info
    emit(report)


def cmd_setup(args):
    layers = load_layers()
    known = sorted(layers["providers"])
    name = args.provider
    if not name:
        name = input("Provider %s [%s]: " % (known, layers["default_provider"])).strip() or layers["default_provider"]
    c = _read_json(CONFIG_PATH)
    c.setdefault("keys", {})
    if c.get("api_key"):  # migrate legacy flat key
        c["keys"].setdefault(layers["default_provider"], c.pop("api_key"))
    if name not in known:
        print("New provider %r (not in defaults.json)." % name)
        base = input("Base URL (e.g. https://api.example.com/v1): ").strip().rstrip("/")
        typ = input("Type [openai|task] (openai): ").strip() or "openai"
        model = input("Default model: ").strip()
        c.setdefault("providers", {})[name] = {"type": typ, "base_url": base, "model": model}
    cur = c["keys"].get(name, "")
    key = getpass.getpass("API key for %s (hidden, Enter = keep %s): " % (name, mask(cur))).strip()
    if key:
        c["keys"][name] = key
    for legacy in ("base_url", "model", "default_size", "extra"):
        c.pop(legacy, None)
    write_config(c)
    print("Saved %s key to %s. Test:  %s check --provider %s" % (name, CONFIG_PATH, SCRIPT, name))


def write_config(cfg):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(CONFIG_PATH.parent, 0o700)
    fd = os.open(str(CONFIG_PATH), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(cfg, fh, indent=2)
    os.chmod(CONFIG_PATH, 0o600)


# =========================================================================== main
def emit(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def die(msg):
    print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
    sys.exit(1)


def add_provider(p):
    p.add_argument("--provider", help="provider name from defaults.json (default: default_provider)")


def add_common(p):
    add_provider(p)
    p.add_argument("prompt", nargs="?", help="prompt text, or `-` to read stdin")
    p.add_argument("--prompt-file", help="read prompt from this file (good for long prompts)")
    p.add_argument("-o", "--out", default="generated.png",
                   help="output path; with -n>1 files get -1, -2 … suffixes")
    p.add_argument("-n", type=int, default=1, help="number of images (default 1)")
    p.add_argument("--size", help="WxH. openai: sent as size. task: converted to aspect_ratio")
    p.add_argument("--aspect-ratio", help="task providers: 1:1, 3:2, 2:3, 16:9, 9:16, 21:9, 5:4 …")
    p.add_argument("--resolution", help="task providers: e.g. 1K (default), 2K, 4K if the model supports it")
    p.add_argument("--quality", help="openai providers: low|medium|high|auto")
    p.add_argument("--response-format", choices=["b64_json", "url"],
                   help="openai providers; only if the provider needs it")
    p.add_argument("--format", choices=["png", "jpeg", "webp"],
                   help="openai providers: output_format (webp/jpeg = smaller files)")
    p.add_argument("--model", help="override model for this call")
    p.add_argument("--base-url", help="override base URL for this call")
    p.add_argument("--extra", help='extra JSON params, e.g. \'{"background":"transparent"}\'')
    p.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    ps = sub.add_parser("setup", help="save an API key (typed hidden)")
    add_provider(ps)
    ps.set_defaults(fn=cmd_setup)
    pc = sub.add_parser("check", help="show config + probe providers")
    add_provider(pc)
    pc.set_defaults(fn=cmd_check)
    pg = sub.add_parser("generate", help="text -> image")
    add_common(pg)
    pg.set_defaults(fn=cmd_generate)
    pe = sub.add_parser("edit", help="image(s) + prompt -> image")
    add_common(pe)
    pe.add_argument("--image", action="append", required=True,
                    help="input/reference image (file, URL or data URL); repeat for several")
    pe.add_argument("--mask", help="openai providers: PNG mask (transparent = area to change)")
    pe.set_defaults(fn=cmd_edit)
    pt = sub.add_parser("task", help="task providers: resume/download a task by id")
    add_provider(pt)
    pt.add_argument("task_id")
    pt.add_argument("-o", "--out", default="generated.png")
    pt.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    pt.add_argument("--model", help=argparse.SUPPRESS)
    pt.add_argument("--base-url", help=argparse.SUPPRESS)
    pt.set_defaults(fn=cmd_task)
    args = ap.parse_args()
    if not getattr(args, "fn", None):
        ap.print_help()
        sys.exit(2)
    args.fn(args)


if __name__ == "__main__":
    main()
