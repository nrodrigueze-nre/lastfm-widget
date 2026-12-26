# lastfm-widget

Every hour, GitHub Actions reads the public Last.fm profile `lartzrodriguez` and writes a summary to `data.json`:
recent tracks, and top tracks, artists, albums, genres and countries for 7 days, 30 days, 12 months and all time.
A phone widget reads that file.

It needs one repository secret, `LASTFM_API_KEY` (Settings > Secrets and variables > Actions).
Countries come from MusicBrainz. Do not put the key in any file: this repository is public.
