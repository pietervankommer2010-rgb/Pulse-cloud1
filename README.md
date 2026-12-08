# Pulse 6.0 — optional Cloud Bridge

**This is source code, not a running cloud service.** It is a single-user collector intended for self-hosting only after applicable Spotify authorization. Spotify's [Developer Policy](https://developer.spotify.com/policy) restricts derived listening metrics and profiles; simply having a Client ID or Premium does not establish permission. Do not enable the collector unless that use has been authorized. No multi-user production hosting or App Store approval is provided.

## What the bridge does

The server periodically reads authorized playback state, independently of whether the Pulse app is open. It observes plausible progress every six seconds while playing and every fifteen seconds while idle, handles rate limits, records recent tracks with unknown duration, and stores incremental snapshots in SQLite. Pulse downloads snapshots when opened or manually synchronized. All actual Spotify calls require a valid OAuth grant. It cannot observe offline playback, cannot guarantee continuous measurements, and does not infer a full track's listening duration. Official Spotify Extended Streaming History imports can fill duration gaps in Pulse.

## Before deployment

You need an always-on Linux server/container host (not Netlify Drop), an HTTPS URL terminating at a secure reverse proxy, a persistent private disk, an approved Spotify developer app and a private random access key. This service is single-user. Do not switch Spotify accounts in the same database. Do not expose the database, environment variables, or token file to the internet; restrict backups and administrator access. The code stores refresh tokens on the private server disk, not encrypted by the app; use encrypted storage and secrets management where possible.

## Configuration

Copy `.env.example` to `.env`. Set these variables on the server, not in the public frontend:

- `PULSE_PUBLIC_URL` = the external HTTPS origin of the collector, e.g. `https://collector.example.com`.
- `PULSE_APP_ORIGIN` = exact origin of your Pulse site, e.g. `https://your-site.netlify.app` (no path).
- `SPOTIFY_CLIENT_ID` = your authorized developer application's Client ID.
- `PULSE_ACCESS_KEY` = private random string of at least 32 characters. Generate with `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
- `SPOTIFY_AUTHORIZED_METRICS=yes` **only if you have applicable permission for this use**. The server refuses to start otherwise.
- Optional: `PORT` (defaults to 8080), `PULSE_DB` (defaults to `/data/pulse.sqlite`).

In the Spotify developer dashboard add the exact callback URI `https://YOUR-COLLECTOR-HOST/callback` to the authorized app. A Client Secret is not needed (OAuth PKCE).

Build and start the container on a server with Docker:

```sh
docker build -t pulse-cloud:6 .
docker volume create pulse-cloud-data
docker run -d --name pulse-cloud --restart unless-stopped \
  --env-file .env -v pulse-cloud-data:/data \
  -p 127.0.0.1:8080:8080 pulse-cloud:6
```

Configure your reverse proxy to terminate TLS and route the HTTPS collector origin to `127.0.0.1:8080`. Use valid HTTPS certificates. The service itself intentionally does not implement TLS. Deploy only one instance per data volume. Set up monitoring and encrypted storage backups. Keep the server running at all times. You can check the public `/health` endpoint to confirm service availability; it discloses no listening history.

## Connect in Pulse

1. Upgrade the separate Pulse web app on your existing Netlify site.
2. Go to Settings > Always-on listening > Configure cloud collector.
3. Enter the collector's HTTPS URL and your private access key (never share the key in chat or publish it). Confirm authorization and choose Save collector.
4. Choose Authorize Spotify, log in through Spotify and accept the requested permissions. Return to Pulse and select Sync cloud.
5. Play a song while Pulse is closed. After a minute or two, open Pulse and check the collector status and known minutes. The first interval may be missed; skipped/paused/seeking or offline time is not counted unless known. If the cloud status is disconnected or stale, do not assume it is collecting.
6. Pulse pauses its direct foreground metering when a collector is configured. Remote data remains separate from the local copy. Disconnect cloud stops remote capture; Delete remote data stops and removes stored remote data. Local history is retained until you clear it in Pulse.

To stop the server independently, run `docker stop pulse-cloud`. To remove the entire persistent database, stop/remove the container and delete its volume (irreversible). You can also remove the authorization from Spotify's account Apps settings. Rotate the access key if it leaks; update the collector and reconnect Pulse.

## Tests

`python -m unittest -v test_meter.py` runs the provided standard-library tests. These passed with simulated playback and a local HTTP test service. Live OAuth, TLS proxy configuration, real account access, rate limiting under sustained production use, recovery after disk failure, and multi-day background capture have not been verified. This is not a production-hardened multi-user service.
