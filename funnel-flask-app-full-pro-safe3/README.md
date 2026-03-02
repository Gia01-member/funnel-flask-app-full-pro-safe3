# Funnel Flask App (SAFE3)

Fixes:
- PDF logo 'broken data stream' -> validate via Pillow before embedding
- Includes a valid placeholder logo.png (transparent)
- Noto font if present, otherwise fallback

Render:
Build: pip install -r requirements.txt
Start: gunicorn wsgi:app
