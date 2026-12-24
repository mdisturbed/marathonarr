"""Every Dispatcharr model call lives here. Tests pass fake models; real() imports the real ones.

Taken from YouTube Channels 0.3.1 (ytc/dispatcharr.py). Channels are named from settings
rather than from YouTube, and there are no channel logos in version one.
"""
from __future__ import annotations

import contextlib
from datetime import datetime, timezone
from types import SimpleNamespace

from .guide import ensure_guide_file

EPG_SOURCE_NAME = "Telecastarr"
TAG = "telecastarr"
GUIDE_REFRESH_HOURS = 6


class AdapterError(Exception):
    pass


def _utc(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, timezone.utc)


def stream_url(port: int, key: str) -> str:
    return f"http://127.0.0.1:{port}/ch/{key}"


class Adapter:
    def __init__(self, models, atomic=None):
        self.m = models
        self._atomic = atomic or contextlib.nullcontext

    @classmethod
    def real(cls) -> "Adapter":
        from django.db import transaction
        from apps.channels.models import (Channel, ChannelGroup, ChannelProfile,
                                          ChannelProfileMembership, ChannelStream, Logo, Stream)
        from apps.epg.models import EPGData, EPGSource, ProgramData
        from core.models import StreamProfile
        return cls(SimpleNamespace(Channel=Channel, ChannelGroup=ChannelGroup,
                                   ChannelStream=ChannelStream, Stream=Stream,
                                   EPGSource=EPGSource, EPGData=EPGData, ProgramData=ProgramData,
                                   StreamProfile=StreamProfile, ChannelProfile=ChannelProfile,
                                   ChannelProfileMembership=ChannelProfileMembership, Logo=Logo),
                   atomic=transaction.atomic)

    # -- lookups ---------------------------------------------------------------------------
    def _by_id(self, model, obj_id):
        return model.objects.filter(id=obj_id).first() if obj_id else None

    def _proxy_profile(self):
        sp = self.m.StreamProfile.objects
        prof = sp.filter(name__iexact="proxy").first() or sp.filter(name__icontains="proxy").first()
        if prof is None:
            raise AdapterError("no stream profile named 'Proxy' exists in Dispatcharr; "
                               "the plugin needs it to pass its local streams through")
        return prof

    def number_clashes(self, numbers, owned_channel_ids) -> dict:
        out = {}
        for n in numbers:
            other = (self.m.Channel.objects.filter(channel_number=n)
                     .exclude(id__in=list(owned_channel_ids)).first())
            if other is not None:
                out[n] = str(getattr(other, "name", "") or f"channel id {other.id}")
        return out

    # -- writes ----------------------------------------------------------------------------
    def ensure_channel(self, cs, number: int, group: str, port: int, guide_path) -> dict:
        m, ids = self.m, dict(cs.dispatcharr or {})
        name = cs.name or cs.key
        url = stream_url(port, cs.key)
        with self._atomic():
            profile = self._proxy_profile()
            grp, _ = m.ChannelGroup.objects.get_or_create(name=group)

            stream = self._by_id(m.Stream, ids.get("stream_id"))
            if stream is None:
                stream = m.Stream.objects.create(name=name, url=url, tvg_id=None,
                                                 stream_profile_id=profile.id)
                try:
                    stream.custom_properties = {TAG: {"key": cs.key}}
                    stream.save(update_fields=["custom_properties"])
                except Exception:
                    pass
            else:
                stream.name, stream.url, stream.stream_profile_id = name, url, profile.id
                stream.save(update_fields=["name", "url", "stream_profile_id"])

            channel = self._by_id(m.Channel, ids.get("channel_id"))
            if channel is None:
                channel = m.Channel.objects.create(name=name, channel_number=number,
                                                   channel_group=grp, stream_profile_id=profile.id)
            else:
                channel.name, channel.channel_number, channel.channel_group = name, number, grp
                channel.stream_profile_id = profile.id
                channel.save(update_fields=["name", "channel_number", "channel_group",
                                            "stream_profile_id"])
            m.ChannelStream.objects.get_or_create(channel=channel, stream=stream,
                                                  defaults={"order": 0})
            # Dispatcharr's own "add channel" switches a new channel on in every channel
            # profile; without a row here a profile-limited login never sees the channel.
            # A row that already exists is left alone, so a channel switched off stays off.
            for prof in m.ChannelProfile.objects.all():
                m.ChannelProfileMembership.objects.get_or_create(
                    channel=channel, channel_profile=prof, defaults={"enabled": True})

            # An XMLTV source that reads a local file in the plugin's data folder.
            ensure_guide_file(guide_path)
            src, _ = m.EPGSource.objects.get_or_create(
                name=EPG_SOURCE_NAME,
                defaults={"source_type": "xmltv", "url": None, "file_path": str(guide_path),
                          "is_active": True, "refresh_interval": GUIDE_REFRESH_HOURS})
            if getattr(src, "file_path", None) != str(guide_path):
                src.file_path = str(guide_path)
                src.save(update_fields=["file_path"])
            epg = self._by_id(m.EPGData, ids.get("epg_data_id"))
            if epg is None:
                epg, _ = m.EPGData.objects.get_or_create(tvg_id=str(number), epg_source=src,
                                                         defaults={"name": name})
            epg.tvg_id, epg.name = str(number), name
            epg.save(update_fields=["tvg_id", "name"])
            channel.epg_data, channel.tvg_id = epg, str(number)
            channel.save(update_fields=["epg_data", "tvg_id"])
        out = {k: v for k, v in ids.items() if k == "logo_id"}
        out.update({"channel_id": channel.id, "stream_id": stream.id, "epg_data_id": epg.id,
                    "number": number})
        return out

    def set_logo(self, cs, url: str):
        """Point the channel at a logo picture by its web address. A logo someone picked by hand
        in Dispatcharr is left as it is. Returns the logo's id, or None when it was left."""
        m, ids = self.m, dict(cs.dispatcharr or {})
        with self._atomic():
            channel = self._by_id(m.Channel, ids.get("channel_id"))
            if channel is None:
                return None
            current = getattr(channel, "logo_id", None)
            if current is None and getattr(channel, "logo", None) is not None:
                current = channel.logo.id
            if current not in (None, ids.get("logo_id")):
                return None
            logo = m.Logo.objects.filter(url=url).first() or \
                m.Logo.objects.create(name=cs.name or cs.key, url=url)
            if current != logo.id:
                channel.logo = logo
                channel.save(update_fields=["logo"])
        return logo.id

    def write_guide(self, cs, progs, now: float) -> int:
        m = self.m
        epg = self._by_id(m.EPGData, (cs.dispatcharr or {}).get("epg_data_id"))
        if epg is None:
            return 0
        tvg = str(epg.tvg_id)
        with self._atomic():
            m.ProgramData.objects.filter(epg=epg, end_time__gt=_utc(now)).delete()
            m.ProgramData.objects.filter(epg=epg, end_time__lt=_utc(now - 86400)).delete()
            rows = []
            for start, end, it in progs:
                if end <= now:
                    continue
                kw = dict(epg=epg, tvg_id=tvg, title=(it.title or "Untitled")[:255],
                          description=it.description or it.sub_title or it.title or "",
                          start_time=_utc(start), end_time=_utc(end))
                if it.sub_title:
                    kw["sub_title"] = it.sub_title[:255]
                rows.append(m.ProgramData(**kw))
            if rows:
                m.ProgramData.objects.bulk_create(rows)
        return len(rows)

    def remove_channel(self, ids: dict) -> None:
        m, ids = self.m, dict(ids or {})
        with self._atomic():
            channel = self._by_id(m.Channel, ids.get("channel_id"))
            stream = self._by_id(m.Stream, ids.get("stream_id"))
            epg = self._by_id(m.EPGData, ids.get("epg_data_id"))
            if channel is not None:
                m.ChannelStream.objects.filter(channel=channel).delete()
                channel.delete()
            if stream is not None:
                m.ChannelStream.objects.filter(stream=stream).delete()
                stream.delete()
            if epg is not None:
                m.ProgramData.objects.filter(epg=epg).delete()
                epg.delete()

    def remove_epg_source_if_empty(self) -> None:
        m = self.m
        src = m.EPGSource.objects.filter(name=EPG_SOURCE_NAME).first()
        if src is not None and not m.EPGData.objects.filter(epg_source=src).exists():
            src.delete()
