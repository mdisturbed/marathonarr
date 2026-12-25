# Telecastarr (Dispatcharr plugin)

<img src="telecastarr/logo.png" alt="Telecastarr" width="128">

Turns your own movies and shows, and public domain films, into TV-style Dispatcharr channels with guide data. A channel can loop one folder, pick from your whole library by decade, genre, rating, franchise, actor or tag, come on the air only for a holiday season, or follow a weekly schedule such as Saturday morning cartoons and evening sitcoms. Titles, plots, episode numbers, genres and ratings come from `.nfo` files, or titles from the file names. Folders of `.strm` files play too, so a folder of archive.org links becomes a channel. Public domain channels come straight from the [Internet Archive, NASA, Open Images and the Library of Congress](#public-domain-channels), with nothing stored.

It is a plugin, not another app: there is no ErsatzTV or media server in the middle. Dispatcharr reads your files through a read-only folder mapping, and the plugin's own ffmpeg plays them.

Requires Dispatcharr 0.34.0 or later. Built against 0.35.0. Uses plugin manifest version 2, so Dispatcharr enforces the capabilities it declares.

## What it does

- Five kinds of channel (see [Channel types](#channel-types)): a folder, a smart channel picked from your library, a public domain channel, a holiday channel, and a schedule built from other channels.
- Channels go in their own group, numbered from a starting number you choose.
- Episodes play in order (season by season, with several shows taking turns), by year, by title, or in a fixed shuffle that stays put between rescans so the guide does not jump around.
- Everyone who tunes in sees the same point in the loop.
- Run times are measured once with ffprobe and remembered.
- New files are picked up by a rescan every few hours; what is on air keeps playing at the same point.
- Files play as they are (see [Playback](#playback)). Only a video or audio track in another codec than the rest of the channel is converted to match. Conversion uses Intel graphics (VAAPI) when the container can see it, and the processor otherwise.
- When every file on a channel has exactly the same format, one ffmpeg joins them, which costs almost nothing.
- A channel that plays one TV show gets the show's logo from [TVmaze](https://www.tvmaze.com/), or the logo you give it.

## What it never touches

- Your media folders. The plugin only reads them; the mapping can (and should) be read-only.
- Anything it did not create. The plugin records the ID of every channel, stream and guide entry it makes and acts only on those. It refuses a channel number another channel already uses.

Everything it writes stays in Dispatcharr's own data folder for the plugin (`/data/plugins/_data/telecastarr/`): its state file, the run-time cache, what the public domain sites answered, and the guide file.

## Settings

| Setting | Default | Notes |
|---|---|---|
| Channels | empty | One per line: `Name = what it plays`. Add `= 3105` to pin a number. A line with only `/folder` uses the folder's name. See [Channel types](#channel-types) |
| Library folders | empty | Folders that `smart:` channels pick from, one per line, for example `/library/Movies` and `/library/TV` |
| Play order | Episodes in order | Or Shuffled (fixed order). For channels that don't set their own `order` |
| Channel group | Telecastarr | Created if missing |
| Starting channel number | 3100 | YouTube Channels starts at 3000 |
| Playback | Play files as they are | Or Convert everything to one format. See [Playback](#playback) |
| Picture size | 1080p | 720p or 1080p; used by Convert everything |
| Video conversion | Automatic | Automatic (Intel graphics if it works, else processor), Intel graphics, or Processor only |
| Join matching files without converting | on | Turn off if such a channel stutters between items |
| Videos per public domain channel | 20 | How many videos such a channel holds at a time. See [Public domain channels](#public-domain-channels) |
| Play .strm files | on | Off plays local files only |
| Look up show logos | on | Show logos from TVmaze for channels that play one TV show |
| Start buffer (seconds) | 30 | When a channel starts, this much is sent at once so Dispatcharr has a buffer, then it plays at normal speed. 0 turns it off. See [Start buffer](#start-buffer) |
| Rescan folders every (minutes) | 360 | |
| Intel graphics device | /dev/dri/renderD128 | |
| Local port | 8800 | Inside the container only. YouTube Channels uses 8799 |
| Time zone for schedules | empty | For schedule blocks and holiday dates, for example `America/New_York`. Empty uses the container's `TZ` |
| Broadcast day starts at | 05:00 | Schedules plan one day at a time from this hour |

Folder paths are paths inside the Dispatcharr container, for example `/library/TV/Tulsa King (2022)` when the host's media folder is mapped to `/library`.

## Channel types

Each line of the Channels setting is `Name = what it plays`, with the parts after the first one separated by semicolons. Upper and lower case don't matter.

```
Tulsa King = /library/TV/Tulsa King (2022)
Random = smart: kind all; order shuffle
80s Movies = smart: kind movies; decade 1980s; order shuffle
Family Night = smart: family; not genre Horror
Back to the Future = smart: collection Back to the Future; order year
Hanks = smart: actor Tom Hanks
Christmas = smart: tag christmas; dates thanksgiving..newyear
Cartoons = smart: genre Animation; family; hidden
Sitcoms = smart: kind shows; genre Comedy; hidden
Movies = smart: kind movies; hidden
Saturday TV = schedule: Sat 07:00-12:00 Cartoons; weekdays 19:00-23:00 Sitcoms; else Movies
Film Noir = archive: collection:Film_Noir; years 1940-1959
Space = nasa: apollo
Newsreels = openimages: newsreels
Film Registry = loc:
```

### Folder

`/folder` plays every video and `.strm` file under that folder. It takes the options below.

### Smart: picked from your library

`smart:` followed by filters picks from every folder under **Library folders**. Each library folder is scanned once per rescan and shared by all smart channels. All filters must match; a comma-separated list inside one filter means any of them.

| Filter | Example | Matches |
|---|---|---|
| `kind` | `kind movies`, `kind shows`, `kind all` | Movies, TV episodes, or both (`kind all` alone is the whole library) |
| `decade` | `decade 1980s`, `decade 80s` | Release year in that decade |
| `years` | `years 1977-1983` | Release year in that range |
| `genre` | `genre Comedy, Family` | Any of these genres |
| `not genre` | `not genre Horror` | None of these genres |
| `family` | `family` | Rated G, PG, TV-Y, TV-Y7, TV-G or TV-PG. Unrated items are left out |
| `rating` | `rating PG-13, TV-14` | Any of these ratings (`US:PG` and `Rated PG` count as `PG`) |
| `collection` | `collection Back to the Future` | Collection (set) name contains this; also `set` or `franchise` |
| `actor` | `actor Tom Hanks` | Any of these actors |
| `director` | `director John Hughes` | Any of these directors |
| `tag` | `tag christmas` | Any of these tags |
| `match` | `match christmas, santa` | Any of these whole words in the title, collection, tags or genres |
| `not match` | `not match horror` | None of these words |
| `in` | `in /library/Movies/Kids, /library/TV/Bluey/Season 1/Bluey - S01E05.mkv` | Only these files, and files under these folders |

A handpicked channel lists its files and folders with `in` and plays them in that order with `order listed`:

```
Christmas Night = smart: in /library/movies/Elf (2003), /library/tv/Bluey/Season 2/Bluey - S02E50 - Christmas Swim.mkv, /library/tv/Rugrats; order listed
```

A file listed twice, or listed and also inside a listed folder, plays once, at its first place. A path with a comma in it can't go in an `in` list, because commas separate the entries.

Episodes take their genre, rating, tags and actors from the show's `tvshow.nfo`, and their year from the episode's air date or the show's first air date.

### Public domain channels

These play from their own sites while someone watches. Nothing is stored except what the sites answered, so a rescan doesn't ask again.

| Line | Plays |
|---|---|
| `archive:` and a search | Videos at the [Internet Archive](https://archive.org) that match an [archive.org search](https://archive.org/advancedsearch.php), most viewed first. For example `archive: collection:Film_Noir`, `archive: collection:classic_tv`, `archive: collection:prelinger AND subject:cars`, or the address of an item or collection page. Upper and lower case matter in collection names |
| `nasa:` and a search | Videos in [NASA's library](https://images.nasa.gov), such as `nasa: apollo` or `nasa: space shuttle` |
| `openimages:` and a set | Dutch films from [Open Images](https://www.openbeelden.nl): `openimages: newsreels`, `openimages: nature`, `openimages: eye`, or another of its sets. Titles and texts are in Dutch |
| `loc:`, with words if you like | The Library of Congress's [Selections from the National Film Registry](https://www.loc.gov/collections/selections-from-the-national-film-registry/), about 70 films. `loc: film noir` narrows it down |

They take `years` or `decade`, `match`, `not match`, `items`, and the options below. `match` and `not match` look at titles and subjects.

**A daily change.** A search can find thousands of videos, so a channel holds 20 at a time (or `items 40`, up to 300) and swaps about a fifth of them each day. A channel of short clips takes more, until it is six hours long or holds 100. An item with many episodes gives a few at a time.

**What may play.** Every item is checked, and no setting turns the check off:

- Internet Archive and Open Images: only items whose license field is a public domain mark, CC0 or a Creative Commons license. On archive.org that label is the uploader's own claim, which the Archive doesn't verify.
- NASA: [NASA's own media](https://www.nasa.gov/nasa-brand-center/images-and-media/) is generally not under copyright in the United States, but some videos use other people's music or footage. Any video whose text mentions copyright, a courtesy credit, music or licensed material is left out.
- Library of Congress: only the collection above, whose films the Library [described as public domain](https://www.loc.gov/item/prn-17-179/) when it opened it.

The guide names the license, the creator where the license asks for it, and the source of every video. Public domain means different things in different countries. Some Creative Commons licenses allow only non-commercial use, and archive.org's [terms](https://archive.org/about/terms) offer its collections for scholarship and research; you are responsible for how you use a channel.

**Not rated.** These videos carry no age ratings, and old exploitation and horror films are among archive.org's most viewed. `family` can't be used on these channels. Use `not match`, or a search that names a suitable collection, and keep them out of a children's profile unless you have looked at what they hold.

**Checking the connection.** `python3 check.py` in the plugin's `mtn` folder searches each source from inside the container and plays a few seconds from each. It changes nothing.

### Options for all of these channels

| Option | Example | Effect |
|---|---|---|
| `order` | `order shuffle` | `episodes`, `shuffle`, `year` (oldest first), `title` (A to Z), or `listed` (smart channels with `in`: the files and folders in the order you list them, a folder's episodes in order). Overrides **Play order** |
| `dates` | `dates thanksgiving..newyear` | On the air only between these days each year (see below). Off the air, the channel is removed from Dispatcharr and keeps its number for next time; a rescan puts it back on when its window opens |
| `hidden` | `hidden` | A pool for schedules: scanned and measured, but no channel of its own. Also `pool` |
| `logo` | `logo https://example.org/tk.png` | The channel's logo, by its web address. Works on schedule lines too |

Days for `dates` are `MM-DD` (`12-01..12-26`) or a holiday name: `newyear`, `valentines`, `stpatricks`, `easter`, `mothersday`, `memorialday`, `fathersday`, `july4`, `laborday`, `halloween`, `thanksgiving`, `christmaseve`, `christmas`, `newyearseve`. Add or take days with `+N` or `-N`, as in `halloween-13..halloween`. A window that ends before it starts runs over New Year. Holidays follow US dates. A channel with dates comes on or goes off the air at the first rescan on its first or last day, so keep **Rescan folders every** at 360 minutes or less.

### Schedule: time blocks from other channels

`schedule:` followed by blocks of `days start-end Channel`, and optionally `else Channel` for the time between blocks (otherwise the first block's channel fills it). The channels named must be folder or smart channels on the list, usually `hidden` ones.

- Days: `Mon` to `Sun`, ranges like `Mon-Fri`, lists like `Sat,Sun`, or `daily`, `weekdays`, `weekends`.
- Times: `07:00`, `7am`, `7:30pm`. A block may run past midnight, such as `daily 23:00-02:00 Movies`. A block's days are calendar days, so `Sat 01:00-03:00` is early Saturday morning.
- Where blocks overlap, the one listed first wins.
- Each block plays whole items from its channel, picking up that channel's own loop where it is. An item that runs past the block's end finishes, and the next block starts after it. Only the last item before the broadcast day ends (05:00 by default) is cut short, so each day starts on time.
- Times use **Time zone for schedules**, or the container's `TZ`.

## Playback

**Play files as they are** (the default) keeps each file's own picture size, frame rate, video and sound. A channel is one continuous stream, and players handle a change of picture size between episodes but not a change of codec. So a channel streams in its most common video codec (H.264 or HEVC) and its most common audio codec, and:

- a file in those codecs plays untouched, whatever its size;
- a file whose audio is in another codec (AC-3 on an E-AC-3 channel, say) keeps its video and has only its audio converted, which costs almost nothing;
- a file whose video is in another codec (an HEVC season on an H.264 channel) has only its video converted to the channel's codec, at its own size, on Intel graphics where it can.

Status says how many items on a channel have a part converted. **Convert everything to one format** makes every item H.264, AAC stereo, 30 fps and the chosen picture size.

## Start buffer

A channel plays at normal speed, so on its own Dispatcharr only ever holds a few seconds of it. With **Start buffer** at 30, the first 30 seconds go out as fast as they can be read when the channel starts, and after that it plays at normal speed, staying 30 seconds ahead. To have viewers start that far back, so a hiccup in reading or converting is covered, set **New Client Buffer** in Dispatcharr's Settings, Proxy, to the same number, and keep **Buffer Chunk TTL** (under Show Advanced Settings) above it; its default of 60 is enough for 30. That Dispatcharr setting applies to all your channels, not only these.

## Logos

With **Look up show logos** on, a channel that plays one TV show gets the show's title art from TVmaze: its title-art image if it has one, else its banner, else its main poster. The show is found by the ids in `tvshow.nfo` (TVDB or IMDb, as Kodi, Emby and Jellyfin write them), or by its title. TVmaze needs no account; its data is licensed CC BY-SA, and the logos come from [TVmaze](https://www.tvmaze.com/). A show TVmaze doesn't know is asked about again after a week, and Status says why a channel has no logo.

Add `logo https://...` to a channel's line to choose its logo yourself. A logo you pick in Dispatcharr's own channel editor is never replaced. Artwork files in a show's folder can't be used: Dispatcharr only shows local logos from its own `/data/logos` folder, which plugins may not write to.

## Actions

| Action | What it does |
|---|---|
| Preview | Shows the channels, numbers and file counts Apply would create, which channels are pools, and when holiday channels are on the air. Changes nothing |
| Apply | Creates or updates the channels, removes channels taken off the list, then starts a scan |
| Rescan now | Scans the folders and measures new files in the background. Also runs by itself |
| Status | Items per channel, loop length, whether it joins or converts, what is on now, the last problem, and whether Intel graphics or the processor is converting |
| Remove | Deletes the plugin's channels and guide entries, after a confirmation. Your files are not touched |

## Install

1. Take a Dispatcharr backup.
2. Map your media folder into the Dispatcharr container read-only, for example `/mnt/user/data/media:/library:ro`. For Intel graphics, also pass `/dev/dri` into the container. Restart the container.
3. On Dispatcharr's Plugins page choose Import, pick `telecastarr-<version>.zip`, enable the plugin and accept the listed capabilities. Restart the container once more, because Dispatcharr starts a plugin's listener only at container start.
4. List your channels (and, for smart channels, your library folders), press Preview, then Apply. A scan starts by itself; press Status to follow it.

## Titles

- Episodes: a `.nfo` beside the file (`<episodedetails>` with `title`, `season`, `episode`, `plot`) wins. Without one, names like `Show - S01E02 - Title.mkv`, `Show.S01E02.mkv`, `1x02 Title.mkv`, or `E02 Title.mkv` inside a `Season 1` folder work. A `tvshow.nfo` in the channel folder names the show.
- Movies: a `.nfo` (`<movie>` with `title`, `premiered` or `year`, `plot`), `movie.nfo` in a folder that holds one movie, or names like `Movie Name (1984).mkv`.
- Smart channels also read `genre`, `mpaa`, `set` (both `<set><name>` and the older `<set>Name</set>`), `actor`/`name`, `director` and `tag`, following the Kodi `.nfo` format that Emby and Jellyfin write.
- Emby and Jellyfin write `.nfo` files when the library's Nfo metadata saver is on. Plex does not, so Plex libraries use file names.
- Extras folders (`Extras`, `Featurettes`, `Trailers` and the like) and files ending in `-trailer` or `-sample` are skipped.

## Good to know

- Each watched channel is one ffmpeg at a time; one whose current item needs converting is one conversion. Intel graphics keeps that light; the processor can manage a few 1080p channels at once on a modern machine.
- A viewer who is already watching keeps the playlist from when they tuned in; new files appear for them after they re-tune.
- `.strm` files may only hold `http` or `https` addresses; anything else is skipped. ffmpeg and ffprobe open those addresses with the user agent `Telecastarr/<version>`.
- The plugin goes online for three things only: `.strm` addresses, TVmaze logo lookups, and public domain channels if you list any. It sends no account or personal data, and asks each public domain site for a channel's list about once a day.
- The first scan of an `openimages:` channel reads that set's whole list, which takes several minutes; later scans ask only for changes.
- Exclude the plugin's group from other plugins that probe or rename channels.
- Smart channels are only as good as the `.nfo` files. A library without them still works with `kind`, `decade` (from the year in the file name), `match` and `in`.
- Not in this version: titles from a media server's API, filler between items, and posters in the guide.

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
