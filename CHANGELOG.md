# Changelog

## 0.4.1

- The README is rewritten for new users: step-by-step install, a first channel, and a table of what to do when something doesn't work.
- The settings page says that the container needs one restart after the plugin is enabled, and messages name the Rescan button by its real name.
- Nothing about how channels are picked or played has changed.

## 0.4.0

- Public domain channels, played from their own sites with nothing stored: `archive:` (Internet Archive), `nasa:`, `openimages:` (Dutch newsreels and nature films) and `loc:` (the Library of Congress's National Film Registry selections).
- Only items marked public domain, CC0 or Creative Commons play, with a credit in the guide. Nothing turns that check off. NASA videos that mention other people's music or footage are left out.
- These channels hold 20 videos at a time (the new Videos per public domain channel setting, or `items 40` on a line) and swap a few each day. What is on the air is never swapped out.
- `not match` leaves out videos by word, on smart and public domain channels.
- `mtn/check.py` tests from inside the container that each source can be reached and played.
- Run times measured before are kept when a folder or site can't be read during a rescan.

## 0.3.1 (unreleased)

- Start buffer: when a channel starts, its first 30 seconds (the new Start buffer setting) go out at once, then it plays at normal speed, so Dispatcharr has a buffer to play from. Set Dispatcharr's New Client Buffer to the same number to have viewers start that far back.
- Handpicked channels: `order listed` plays the files and folders of a smart channel's `in` list in the order they are written. `in` takes single files as well as folders.
- The plugin has its own icon on Dispatcharr's Plugins page.

## 0.3.0

- Direct play is the new default: files play as they are, at their own size. Only a video or audio track in another codec than the channel's most common one is converted to match. The old behaviour is the Playback setting's "Convert everything to one format".
- HEVC files that all match are joined as they are, like H.264.
- Show logos: a channel that plays one TV show gets its logo from TVmaze (no account), found by the TVDB or IMDb id in `tvshow.nfo` or by title. `logo https://...` on a channel's line sets one by hand. A logo picked in Dispatcharr is kept.

## 0.2.0 (unreleased)

More channel types.

- Smart channels (`smart:`) pick from your library folders by kind, decade or years, genre, family-safe rating, rating, collection, actor, director, tag, words or folder.
- Holiday channels: `dates thanksgiving..newyear` puts a channel on the air only in that window each year, with US holidays by name or `MM-DD`.
- Schedule channels (`schedule:`) play other channels in weekly time blocks, such as Saturday morning cartoons and evening sitcoms, with a guide that follows the schedule.
- `hidden` channels are pools for schedules with no channel of their own.
- Per-channel `order`, with new `year` and `title` orders. In episode order, several shows on one channel take turns.
- Reads genre, rating, set, actors, director, tags and air dates from `.nfo` files, and `movie.nfo`; episodes inherit from `tvshow.nfo`.
- New settings: Library folders, Time zone for schedules, Broadcast day starts at.

## 0.1.0 (unreleased)

First version: the folder source.

- Folders of video files and `.strm` files become looping channels with guide data.
- Titles from `.nfo` files or file names; run times from ffprobe, cached.
- Joins matching H.264 files as they are; converts mixed files while they play, on Intel graphics (VAAPI) with the processor as the fallback.
- Manifest version 2.
