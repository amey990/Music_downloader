# Local MP3 Downloader

A small private web app for downloading MP3 files from videos or playlists you are allowed to download.

The default output folder is your Windows Downloads folder:

```text
C:\Users\ameym\Downloads
```

## Run Locally

```powershell
cd "D:\music downloader"
python -m pip install -r requirements.txt
python app.py
```

Then open the URL printed in the terminal, usually:

```text
http://127.0.0.1:8765
```

## Use

1. Paste a video or playlist URL.
2. Keep the output folder as `C:\Users\ameym\Downloads`, or enter another folder.
3. Optionally enter your SD card music folder, such as `E:\Music`.
4. Press `Start`.

The app keeps a `.downloaded.txt` archive in the output folder so repeated playlist runs skip tracks already downloaded.

## Configuration

Settings can be provided with environment variables:

```powershell
$env:PORT="8765"
$env:DEFAULT_OUTPUT_DIR="C:\Users\ameym\Downloads"
$env:OPEN_BROWSER="1"
python app.py
```

Useful variables:

- `HOST`: defaults to `127.0.0.1`.
- `PORT`: defaults to `8765`.
- `DEFAULT_OUTPUT_DIR`: defaults to your user Downloads folder.
- `OPEN_BROWSER`: set `0` for server/container use.
- `MAX_TASKS`: defaults to `2`.
- `APP_TOKEN`: optional `X-App-Token` requirement for private hosted use.
- `YTDLP_COOKIES_FILE`: optional cookies file path for hosted environments where YouTube asks for sign-in verification.

## Deployment

Read [DEPLOYMENT.md](DEPLOYMENT.md) before deploying. The full downloader should run on a long-running host or container. Vercel is not a good fit for the actual conversion worker because MP3 generation needs writable storage, large responses, and longer request processing.

Only use this for audio you own, created, or have permission to download.
