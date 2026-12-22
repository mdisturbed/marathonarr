# Changelog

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
