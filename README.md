# Telecastarr (Dispatcharr plugin)

<img src="telecastarr/logo.png" alt="Telecastarr" width="128">

Telecastarr turns your own movies and shows, and public domain films, into TV-style channels in Dispatcharr, with guide data. Each channel plays around the clock, and everyone who tunes in sees the same thing at the same moment, like real TV.

- **One show or folder:** a channel that loops everything in it.
- **Smart picks:** 80s movies, family comedies, one actor or one franchise, chosen from your library.
- **Schedules:** cartoons on Saturday morning, sitcoms in the evening.
- **Holiday channels:** on the air only for the season.
- **Public domain films:** played straight from the Internet Archive, NASA, Open Images and the Library of Congress, with nothing stored.

It runs inside Dispatcharr and needs no other app or media server. Your media folders are only ever read.

**On this page:** [Install](#install) · [Your first channel](#your-first-channel) · [If something doesn't work](#if-something-doesnt-work) · [Channel types](#channel-types) · [Settings](#settings) · [Playback](#playback) · [Titles and .nfo files](#titles) · [Updating and removing](#updating-and-removing)

## What you need

- Dispatcharr 0.34.0 or later. Tested on 0.34.1 and 0.35.1 with the all-in-one container. Setups with separate web and celery containers haven't been tested.
- For channels from your own files: your media folder mapped into the Dispatcharr container (step 2 below). Public domain channels don't need this.
- Optional: an Intel graphics chip, to convert the few files that need it without loading the processor.

ffmpeg and ffprobe come with Dispatcharr. Nothing else is installed.

## Install

1. **Back up Dispatcharr:** in Settings, Backup & Restore, press Create Backup.
2. **Let Dispatcharr see your media.** Skip this if you only want public domain channels. In the `dispatcharr` service of your `docker-compose.yml`, add a line under `volumes`, with your own folder on the left:

   ```yaml
       volumes:
         - dispatcharr_data:/data              # already there; leave it as it is
         - /path/to/your/media:/library:ro     # add this; :ro means read-only
       devices:                                # optional, for Intel graphics
         - /dev/dri:/dev/dri
   ```

   Then run `docker compose up -d` in the folder that holds that file. On Unraid with a template, add a path with container path `/library`, access mode read-only, and your media share as the host path.
3. **Install the plugin,** in one of two ways:
   - From Dispatcharr: on the Plugins page open Find Plugins, search for Telecastarr and install it. Dispatcharr then tells you about updates.
   - By hand: download `telecastarr-<version>.zip` from [Releases](https://github.com/mdisturbed/telecastarr/releases), then upload it with the install (or import) button on the Plugins page.
4. **Enable it** and accept the capabilities it lists. [What it does with them](#what-it-can-reach) is explained below.
5. **Restart the Dispatcharr container once,** for example with `docker restart dispatcharr`. Dispatcharr only starts a plugin's player when the container starts, so channels won't play until you do this.

## Your first channel

Open Telecastarr on the Plugins page and go to its settings.

1. In **Channels**, write one line per channel: a name, an equals sign, and what it plays. To try it without any files of your own:

   ```
   Space = nasa: apollo
   ```

   To play one of your own shows, use its folder **as the container sees it**. If `/path/to/your/media` is mapped to `/library`, then `/path/to/your/media/TV/Tulsa King` is:

   ```
   Tulsa King = /library/TV/Tulsa King
   ```

2. For channels that pick from your whole library, fill in **Library folders**, one per line, such as `/library/Movies` and `/library/TV`. Then a line like this works:

   ```
   80s Movies = smart: kind movies; decade 1980s; order shuffle
   ```

3. Save the settings.
4. Press **Preview**. It shows what would be made, and any problem with a line. It changes nothing.
5. Press **Apply**. It makes the channels and starts the first scan, which measures how long each file is. A large library takes a while.
6. Press **Status** to follow the scan. When a channel shows its items and what is on now, it's ready.
7. Refresh the channel list and guide in your TV app. The channels are in the group **Telecastarr**, from number 3100.

There are more [example lines](#channel-types) below.

## If something doesn't work

| What you see | What to do |
|---|---|
| A channel is listed but won't play | Restart the Dispatcharr container once; it's needed after enabling the plugin. On Dispatcharr 0.34, also restart it after installing or updating any plugin |
| "is not a folder this container can see" | The path must be the one inside the container, and upper and lower case matter. `docker exec dispatcharr ls /library` shows what the container sees |
| "nothing to play on this channel yet" | The first scan is still running, or it found nothing. Press Status |
| "nothing in your library folders matches" | Smart filters such as `genre` and `family` need [`.nfo` files](#titles). Try the line with only `kind` first |
| "channel number ... is already used" | Change **Starting channel number**, or add a free number to the line, such as `= 3150` |
| The channel isn't in your TV app | Refresh the app's channel list. If your login uses a channel profile, check that the channel is on in it |
| The guide is empty | It's filled when a scan finishes. Then refresh the guide in your TV app |
| Status says the processor is converting | Intel graphics isn't in the container; see step 2 of [Install](#install). It works without, but uses more processor time |
| "no stream profile named 'Proxy' exists" | The plugin uses Dispatcharr's built-in Proxy stream profile. Add it back under that name |
| A picture or sound problem between items | Turn off **Join matching files without converting**. If that doesn't help, set **Playback** to Convert everything to one format |

Still stuck? Open an [issue](https://github.com/mdisturbed/telecastarr/issues) with your Dispatcharr version, the channel's line and what Status says.

## Channel types

Each line of the **Channels** setting is `Name = what it plays`. Semicolons separate the parts after that. Three more things a line can do:

- `Name = what it plays = 3105` gives the channel a fixed number.
- A line that is only a folder, such as `/library/TV/Columbo`, uses the folder's name.
- A line that starts with `#` is skipped.

Upper and lower case matter only in folder and file paths and in archive.org searches.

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

A folder's path plays every video and `.strm` file in it and in its subfolders. It takes the [options](#options-for-all-of-these-channels) below, as in `Christmas = /library/Christmas; dates thanksgiving..newyear`.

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

**Checking the connection.** This tests each site from inside the container and plays a few seconds from each. It changes nothing:

```
docker exec dispatcharr python3 -B /data/plugins/telecastarr/mtn/check.py
```

### Options for all of these channels

| Option | Example | Effect |
|---|---|---|
| `order` | `order shuffle` | `episodes`, `shuffle`, `year` (oldest first), `title` (A to Z), or `listed` (smart channels with `in`: the files and folders in the order you list them, a folder's episodes in order). Overrides **Play order** |
| `dates` | `dates thanksgiving..newyear` | On the air only between these days each year (see below). Off the air, the channel is removed from Dispatcharr and keeps its number for next time; a rescan puts it back on when its window opens |
| `hidden` | `hidden` | A pool for schedules: scanned and measured, but no channel of its own. Also `pool` |
| `logo` | `logo https://example.org/tk.png` | The channel's logo, by its web address. Works on schedule lines too |

Days for `dates` are `MM-DD` (`12-01..12-26`) or a holiday name: `newyear`, `valentines`, `stpatricks`, `easter`, `mothersday`, `memorialday`, `fathersday`, `july4`, `laborday`, `halloween`, `thanksgiving`, `christmaseve`, `christmas`, `newyearseve`. Add or take days with `+N` or `-N`, as in `halloween-13..halloween`. A window that ends before it starts runs over New Year. Holidays follow US dates. A channel with dates comes on or goes off the air at the first rescan on its first or last day, so keep **Rescan folders every** at 360 minutes or less.

### Schedule: time blocks from other channels

`schedule:` followed by blocks of `days start-end Channel`, and optionally `else Channel` for the time between blocks (otherwise the first block's channel fills it). The channels it names must be on the list too, and can be any type except another schedule. Give a channel `hidden` if it's only there for schedules.

- Days: `Mon` to `Sun`, ranges like `Mon-Fri`, lists like `Sat,Sun`, or `daily`, `weekdays`, `weekends`.
- Times: `07:00`, `7am`, `7:30pm`. A block may run past midnight, such as `daily 23:00-02:00 Movies`. A block's days are calendar days, so `Sat 01:00-03:00` is early Saturday morning.
- Where blocks overlap, the one listed first wins.
- Each block plays whole items from its channel, picking up that channel's own loop where it is. An item that runs past the block's end finishes, and the next block starts after it. Only the last item before the broadcast day ends (05:00 by default) is cut short, so each day starts on time.
- Times use **Time zone for schedules**, or the container's `TZ`.

## Settings

Only **Channels** has to be filled in, and **Library folders** if you use `smart:` lines. The rest can stay as they are.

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
| Rescan folders every (minutes) | 360 | How often new and removed files are noticed |
| Intel graphics device | /dev/dri/renderD128 | Change only if the container shows the chip under another name |
| Local port | 8800 | Inside the container only. YouTube Channels uses 8799 |
| Time zone for schedules | empty | For schedule blocks and holiday dates, for example `America/New_York`. Empty uses the container's `TZ` |
| Broadcast day starts at | 05:00 | Schedules plan one day at a time from this hour |

Folder paths are always the ones inside the Dispatcharr container.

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

## Titles

Titles, plots, genres and ratings come from `.nfo` files, the small text files that Emby, Jellyfin and Kodi can write beside each video. Without them, titles come from the file names.

- Episodes: a `.nfo` beside the file (`<episodedetails>` with `title`, `season`, `episode`, `plot`) wins. Without one, names like `Show - S01E02 - Title.mkv`, `Show.S01E02.mkv`, `1x02 Title.mkv`, or `E02 Title.mkv` inside a `Season 1` folder work. A `tvshow.nfo` in the channel folder names the show.
- Movies: a `.nfo` (`<movie>` with `title`, `premiered` or `year`, `plot`), `movie.nfo` in a folder that holds one movie, or names like `Movie Name (1984).mkv`.
- Smart channels also read `genre`, `mpaa`, `set` (both `<set><name>` and the older `<set>Name</set>`), `actor`/`name`, `director` and `tag`, following the Kodi `.nfo` format that Emby and Jellyfin write.
- Emby and Jellyfin write `.nfo` files when the library's Nfo metadata saver is on. Plex does not, so Plex libraries use file names.
- Extras folders (`Extras`, `Featurettes`, `Trailers` and the like) and files ending in `-trailer` or `-sample` are skipped.

## Actions

| Action | What it does |
|---|---|
| Preview | Shows the channels, numbers and file counts Apply would create, which channels are pools, and when holiday channels are on the air. Changes nothing |
| Apply | Creates or updates the channels, removes channels taken off the list, then starts a scan |
| Rescan (Rescan now) | Scans the folders and measures new files in the background. Also runs by itself |
| Status | Items per channel, loop length, whether it joins or converts, what is on now, the last problem, and whether Intel graphics or the processor is converting |
| Remove | Deletes the plugin's channels and guide entries, after a confirmation. Your files are not touched |

## What it can reach

**Your files.** The plugin only reads your media folders, so map them read-only. Everything it writes stays in Dispatcharr's own data folder for the plugin (`/data/plugins/_data/telecastarr/`): its list of channels, the run times, what the public domain sites answered, and the guide file.

**Dispatcharr.** It records the ID of every channel, stream and guide entry it makes and changes only those. It refuses a channel number that another channel already uses.

**The internet.** It goes online for three things only, and sends no account or personal data:

- addresses inside your own `.strm` files;
- show logos: with **Look up show logos** on (the default), the title or ID of a show is sent to [TVmaze](https://www.tvmaze.com/). Turn the setting off and nothing is sent;
- public domain channels, if you list any. Each site is asked for a channel's list about once a day.

| Capability | What it's for |
|---|---|
| Run a persistent background service | The player that serves the channels, and the regular rescan |
| Listen for network connections | That player listens on `127.0.0.1` inside the container; nothing outside can reach it |
| Run host processes | Running Dispatcharr's own ffmpeg and ffprobe |
| Access external network services | The three things above |
| Run background tasks | Scanning folders without holding up the page |

## Good to know

- Episodes play season by season, with several shows on one channel taking turns. A shuffle keeps the same order between rescans, so the guide doesn't jump around.
- New files are picked up by a rescan every few hours, and what is on the air keeps playing.
- Each watched channel is one ffmpeg at a time; one whose current item needs converting is one conversion. Intel graphics keeps that light; the processor can manage a few 1080p channels at once on a modern machine.
- A viewer who is already watching keeps the playlist from when they tuned in; new files appear for them after they re-tune.
- `.strm` files may only hold `http` or `https` addresses; anything else is skipped. ffmpeg and ffprobe open those addresses with the user agent `Telecastarr/<version>`.
- The first scan of an `openimages:` channel reads that set's whole list, which takes several minutes; later scans ask only for changes.
- Exclude the plugin's group from other plugins that probe or rename channels.
- Smart channels are only as good as the `.nfo` files. A library without them still works with `kind`, `decade` (from the year in the file name), `match` and `in`.
- Not in this version: titles from a media server's API, filler between items, and posters in the guide.

## Updating and removing

**Update:** if you installed from Find Plugins, press Update there. If you installed by hand, upload the new zip the same way. Your channels and settings are kept. If channels stop playing afterwards, restart the Dispatcharr container.

**Remove:** press **Remove** in the plugin first, which deletes its channels and guide entries, and then uninstall it. Uninstalling alone leaves the channels behind. Your media is never touched.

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
