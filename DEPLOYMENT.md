# Deployment Notes

## Vercel

This project is not a good fit for running the full downloader on Vercel Functions.

Current Vercel constraints that matter here:

- Functions have a read-only filesystem and only `/tmp` scratch space.
- Function responses are limited in size, while MP3 files are commonly larger than the response limit.
- Downloads and playlist conversion can run longer than a single request should.
- A deployed web app cannot write directly to `C:\Users\ameym\Downloads`; the browser can only download a returned file.

To use Vercel for this project, deploy only a frontend/control page and move the actual download worker to a long-running host or queue-backed worker. For a true cloud deployment, the worker should upload finished MP3s to object storage, then return a signed download link.

## Recommended Production Shape

Use a long-running host such as a VPS, Render, Railway, Fly.io, or a home server.

The app is ready for container deployment:

```powershell
docker build -t local-mp3-downloader .
docker run --rm -p 8765:8765 -v "${PWD}\downloads:/data/downloads" local-mp3-downloader
```

Then open:

```text
http://127.0.0.1:8765
```

## Environment

Copy `.env.example` to `.env` for local documentation of your settings, or set environment variables directly.

Important variables:

- `HOST`: use `127.0.0.1` locally, `0.0.0.0` in Docker.
- `PORT`: default `8765`.
- `DEFAULT_OUTPUT_DIR`: where MP3 files are saved.
- `OPEN_BROWSER`: set `0` for hosted/container use.
- `MAX_TASKS`: max concurrent download jobs.
- `APP_TOKEN`: optional protection for `POST /api/download` when used behind a private proxy.
- `YTDLP_COOKIES_FILE`: optional path to a Netscape-format cookies file for yt-dlp.

## Render YouTube Bot Check

If Render shows an error like:

```text
Sign in to confirm you're not a bot.
Use --cookies-from-browser or --cookies for authentication.
```

YouTube is blocking the cloud server IP. This is common on hosted services and is separate from the app code.

The app supports a server-side cookies file:

1. Export YouTube cookies from your browser in Netscape cookies.txt format.
2. In the Render dashboard, open your service.
3. Go to **Environment**.
4. Add a **Secret File** containing the cookies text.
5. Set this environment variable to that file path:

```text
YTDLP_COOKIES_FILE=/etc/secrets/youtube-cookies.txt
```

Also make sure these production variables are set:

```text
HOST=0.0.0.0
OPEN_BROWSER=0
DEFAULT_OUTPUT_DIR=/data/downloads
MAX_TASKS=1
```

Never commit `cookies.txt` to GitHub. Treat it like a password. If downloads still fail after adding cookies, refresh the exported cookies and redeploy/restart the service.
