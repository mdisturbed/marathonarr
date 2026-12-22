# Telecastarr (Dispatcharr plugin)

Turns folders of your own movies and shows into TV-style Dispatcharr channels. Each folder you list becomes one channel that plays its videos back to back on a loop, with guide data: show and episode titles, plots and episode numbers from `.nfo` files, or titles from the file names. Folders of `.strm` files play too, so a folder of archive.org links becomes a channel.

It is a plugin, not another app: there is no ErsatzTV or media server in the middle. Dispatcharr reads your files through a read-only folder mapping, and the plugin's own ffmpeg plays them.

Requires Dispatcharr 0.34.0 or later. Built against 0.35.0. Uses plugin manifest version 2, so Dispatcharr enforces the capabilities it declares.

## What it does

- One channel per folder, in its own group, numbered from a starting number you choose.
- Episodes play in order (season by season), or in a fixed shuffle that stays put between rescans so the guide does not jump around.
- Everyone who tunes in sees the same point in the loop.
- Run times are measured once with ffprobe and remembered.
- New files are picked up by a rescan every few hours; what is on air keeps playing at the same point.
- Mixed files are converted while they play to one format per channel (H.264, AAC stereo, 30 fps, 720p or 1080p), so items of any size or codec follow each other cleanly. Conversion uses Intel graphics (VAAPI) when the container can see it, and the processor otherwise.
- When every file on a channel is already H.264 with the same size and audio, the files are joined as they are, which costs almost nothing.

## What it never touches

- Your media folders. The plugin only reads them; the mapping can (and should) be read-only.
- Anything it did not create. The plugin records the ID of every channel, stream and guide entry it makes and acts only on those. It refuses a channel number another channel already uses.

Everything it writes stays in Dispatcharr's own data folder for the plugin (`/data/plugins/_data/telecastarr/`): its state file, the run-time cache and the guide file.

## Settings

| Setting | Default | Notes |
|---|---|---|
| Channels | empty | One per line: `Name = /folder`. Add `= 3105` to pin a number. A line with only `/folder` uses the folder's name |
| Play order | Episodes in order | Or Shuffled (fixed order) |
| Channel group | Telecastarr | Created if missing |
| Starting channel number | 3100 | YouTube Channels starts at 3000 |
| Picture size | 1080p | 720p or 1080p; what every item is converted to |
| Video conversion | Automatic | Automatic (Intel graphics if it works, else processor), Intel graphics, or Processor only |
| Join matching files without converting | on | Turn off if such a channel stutters between items |
| Play .strm files | on | The only reason the plugin goes online; off plays local files only |
| Rescan folders every (minutes) | 360 | |
| Intel graphics device | /dev/dri/renderD128 | |
| Local port | 8800 | Inside the container only. YouTube Channels uses 8799 |

Folder paths are paths inside the Dispatcharr container, for example `/library/TV/Tulsa King (2022)` when the host's media folder is mapped to `/library`.

## Actions

| Action | What it does |
|---|---|
| Preview | Shows the channels, numbers and file counts Apply would create. Changes nothing |
| Apply | Creates or updates the channels, removes channels taken off the list, then starts a scan |
| Rescan now | Scans the folders and measures new files in the background. Also runs by itself |
| Status | Items per channel, loop length, whether it joins or converts, what is on now, the last problem, and whether Intel graphics or the processor is converting |
| Remove | Deletes the plugin's channels and guide entries, after a confirmation. Your files are not touched |

## Install

1. Take a Dispatcharr backup.
2. Map your media folder into the Dispatcharr container read-only, for example `/mnt/user/data/media:/library:ro`. For Intel graphics, also pass `/dev/dri` into the container. Restart the container.
3. On Dispatcharr's Plugins page choose Import, pick `telecastarr-<version>.zip`, enable the plugin and accept the listed capabilities. Restart the container once more, because Dispatcharr starts a plugin's listener only at container start.
4. List your folders, press Preview, then Apply. A scan starts by itself; press Status to follow it.

## Titles

- Episodes: a `.nfo` beside the file (`<episodedetails>` with `title`, `season`, `episode`, `plot`) wins. Without one, names like `Show - S01E02 - Title.mkv`, `Show.S01E02.mkv`, `1x02 Title.mkv`, or `E02 Title.mkv` inside a `Season 1` folder work. A `tvshow.nfo` in the channel folder names the show.
- Movies: a `.nfo` (`<movie>` with `title`, `year`, `plot`), or names like `Movie Name (1984).mkv`.
- Emby and Jellyfin write `.nfo` files when the library's Nfo metadata saver is on. Plex does not, so Plex libraries use file names.
- Extras folders (`Extras`, `Featurettes`, `Trailers` and the like) and files ending in `-trailer` or `-sample` are skipped.

## Good to know

- Each watched channel that needs converting is one ffmpeg conversion. Intel graphics keeps that light; the processor can manage a few 1080p channels at once on a modern machine.
- A viewer who is already watching keeps the playlist from when they tuned in; new files appear for them after they re-tune.
- `.strm` files may only hold `http` or `https` addresses; anything else is skipped. ffmpeg and ffprobe open those addresses with the user agent `Telecastarr/<version>`.
- Exclude the plugin's group from other plugins that probe or rename channels.
- Not in this version: titles from a media server's API, time-slot schedules, filler between items, posters in the guide, and the public domain sources (Internet Archive, NASA, Open Images, Library of Congress), which are planned for a later version.

## Development

```
python3 -m pytest -q          # the playback tests need ffmpeg
python3 scripts/build_zip.py  # writes dist/telecastarr-<version>.zip
```

`plugin.json` is generated from the `Plugin` class by `scripts/gen_manifest.py`; edit `plugin.py`, not the manifest. The clock maths, guide writer, Dispatcharr records and local server come from [YouTube Channels](https://github.com/mdisturbed/dispatcharr-youtube-channels) 0.3.1; a fix to that shared code in one plugin should be copied to the other.

## Releasing

1. Raise `VERSION` in `telecastarr/mtn/__init__.py` and run `python3 scripts/gen_manifest.py`.
2. Commit, then tag the commit `v<version>` and push the tag.
3. The release workflow runs the tests, builds the zip and attaches it to a GitHub release for that tag.

## License

MIT. See `LICENSE`.
