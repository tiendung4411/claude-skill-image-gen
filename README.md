# image-gen — Claude Code skill gọi API tạo ảnh riêng

Skill cho Claude Code: tự tạo/sửa ảnh (hero, illustration, logo concept, icon…) qua API ảnh OpenAI-compatible của bạn khi thiết kế web/app.

## Cài trên máy mới (1 lệnh)

```bash
git clone <repo-url> ~/.claude/skills/image-gen && IMAGEGEN_API_KEY=sk-xxx ~/.claude/skills/image-gen/install.sh
```

Bỏ `IMAGEGEN_API_KEY=...` thì installer sẽ hỏi key (gõ ẩn).
Installer sẽ: đặt skill vào `~/.claude/skills/image-gen`, lưu key vào `~/.config/imagegen/config.json` (chmod 600, **không** nằm trong git), thêm quyền chạy CLI không hỏi + chặn Claude đọc file key vào `~/.claude/settings.json` (có backup), rồi gọi `check`.

## Cập nhật trên mọi máy

```bash
git -C ~/.claude/skills/image-gen pull
```

## Đổi provider / model mặc định

Sửa `defaults.json` (không chứa bí mật, đi theo git). Key luôn nằm riêng ở `~/.config/imagegen/config.json` hoặc env `IMAGEGEN_API_KEY`.

## Dùng tay

```bash
python3 ~/.claude/skills/image-gen/scripts/imagegen.py check
python3 ~/.claude/skills/image-gen/scripts/imagegen.py generate "prompt" -o out.webp --format webp --size 1536x1024
python3 ~/.claude/skills/image-gen/scripts/imagegen.py edit "đổi nền xanh" --image in.png -o out.png
```
