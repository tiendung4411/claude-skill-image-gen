# image-gen — Claude Code skill gọi API tạo ảnh riêng

Skill cho Claude Code: tự tạo/sửa ảnh (hero, illustration, logo concept, icon…) qua API ảnh OpenAI-compatible của bạn khi thiết kế web/app.

## Cài trên máy mới (1 lệnh)

```bash
gh repo clone tiendung4411/claude-skill-image-gen ~/.claude/skills/image-gen
IMAGEGEN_API_KEY_APITHAT=sk-... IMAGEGEN_API_KEY_XPIKI=sk-... ~/.claude/skills/image-gen/install.sh
```

Bỏ các biến `IMAGEGEN_API_KEY_*` thì installer sẽ hỏi key từng provider (gõ ẩn, Enter để bỏ qua provider đó).
Installer sẽ: đặt skill vào `~/.claude/skills/image-gen`, lưu key vào `~/.config/imagegen/config.json` (chmod 600, **không** nằm trong git), thêm quyền chạy CLI không hỏi + chặn Claude đọc file key vào `~/.claude/settings.json` (có backup), rồi gọi `check`.

## Cập nhật trên mọi máy

```bash
git -C ~/.claude/skills/image-gen pull
```

## Provider

- `apithat` (mặc định, đồng bộ, nhiều model) và `xpiki` (task bất đồng bộ, đúng tỉ lệ khung hình).
- Thêm/đổi provider hoặc model mặc định: sửa `defaults.json` (không chứa bí mật, đi theo git).
- Key nằm riêng từng máy ở `~/.config/imagegen/config.json` (`keys.<provider>`) hoặc env `IMAGEGEN_API_KEY_<PROVIDER>`.
- Thêm key cho một provider: `python3 ~/.claude/skills/image-gen/scripts/imagegen.py setup --provider xpiki`

## Dùng tay

```bash
python3 ~/.claude/skills/image-gen/scripts/imagegen.py check
python3 ~/.claude/skills/image-gen/scripts/imagegen.py generate "prompt" -o out.webp --format webp --size 1536x1024
python3 ~/.claude/skills/image-gen/scripts/imagegen.py edit "đổi nền xanh" --image in.png -o out.png
```
