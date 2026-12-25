"""Stand-ins for the four public domain sites. The answers keep the shape and field values read
from the real sites on December 24, 2026, cut down to a few items each."""
import json
import re
import urllib.parse

PDM = "http://creativecommons.org/publicdomain/mark/1.0/"
OLD_PD = "http://creativecommons.org/licenses/publicdomain/"


def mp4(name, length, original=None, fmt="h.264", height="480"):
    f = {"name": name, "format": fmt, "source": "derivative" if original else "original",
         "length": str(length), "height": height, "width": "640"}
    if original:
        f["original"] = original
    return f


ARCHIVE = {
    "his_girl_friday": {
        "metadata": {"identifier": "his_girl_friday", "title": "His Girl Friday", "year": "1940",
                     "licenseurl": OLD_PD, "director": "Howard Hawks", "subject": "romance;comedy",
                     "description": "<p>Hildy, the journalist former wife of newspaper editor Walter Burns&nbsp;visits.</p>"},
        "files": [mp4("his_girl_friday.mp4", 5504.57, "his_girl_friday.mpeg"),
                  mp4("his_girl_friday.mpeg", 5504.14, fmt="MPEG2"),
                  mp4("his_girl_friday.ogv", 5504.08, "his_girl_friday.mpeg", "Ogg Video", "304"),
                  mp4("his_girl_friday_512kb.mp4", 5504.52, "his_girl_friday.mpeg", "512Kb MPEG4", "240"),
                  {"name": "his_girl_friday.mp3", "format": "MP3", "source": "derivative",
                   "original": "his_girl_friday.mpeg", "length": "91:44"},
                  {"name": "his_girl_friday.thumbs/x_000001.jpg", "format": "Thumbnail", "source": "derivative"}]},
    "Sintel": {
        "metadata": {"identifier": "Sintel", "title": "Sintel", "year": "2010", "creator": "Blender Foundation",
                     "licenseurl": "http://creativecommons.org/licenses/by/3.0/", "subject": "animation"},
        "files": [mp4("sintel-2048-stereo.mp4", 888.06, fmt="MPEG4", height="872"),
                  mp4("sintel-2048-stereo_512kb.mp4", 888.05, "sintel-2048-stereo.mp4", "512Kb MPEG4")]},
    "Bonanza_pd": {
        "metadata": {"identifier": "Bonanza_pd", "title": "Bonanza public domain episodes", "licenseurl": PDM,
                     "description": "Public domain episodes of the TV show Bonanza", "subject": "bonanza"},
        "files": [x for n in range(1, 31) for x in (
            mp4(f"Bonanza s01e{n:02d}.mp4", 2896.0, fmt="MPEG4", height="360"),
            mp4(f"Bonanza s01e{n:02d}.ogv", 2896.0, f"Bonanza s01e{n:02d}.mp4", "Ogg Video", "300"))]},
    # In the search with a good license, but its own record says otherwise by now.
    "changed_mind": {"metadata": {"identifier": "changed_mind", "title": "Changed Mind",
                                  "licenseurl": "http://example.org/all-rights-reserved"},
                     "files": [mp4("changed_mind.mp4", 100)]},
    "sex_madness": {"metadata": {"identifier": "sex_madness", "title": "Sex Madness", "date": "1938",
                                 "licenseurl": OLD_PD, "subject": "exploitation;melodrama"},
                    "files": [mp4("sex_madness.mp4", 3117.52, "sex_madness.mpeg")]},
}
SEARCH_LICENSE = {"changed_mind": PDM}


def nasa_item(nasa_id, title, **more):
    return {"href": f"https://images-assets.nasa.gov/video/{nasa_id}/collection.json",
            "data": [dict({"center": "HQ", "date_created": "2020-03-18T00:00:00Z", "media_type": "video",
                           "nasa_id": nasa_id, "title": title, "description": title}, **more)]}


NASA = [nasa_item("al worden_fixed", "Remembering Apollo 15 Astronaut Al Worden", keywords=["Apollo 15", "Moon"]),
        nasa_item("Apollo 15 Never Been on a Ride like this", "Apollo 15",
                  description="First deep space spacewalk.  Music courtesy of Gothic Storm Music"),
        nasa_item("KSC-20201029-MH", "GALORE Testing", keywords=["For copyright and restrictions", "refer to"]),
        nasa_item("GPM Launch", "GPM Launch and Deploy Animation: Launch No Music"),
        nasa_item("NDTV000908_Apollo", "Apollo Digest Series", center="AFRC", keywords=["Apollo"])]


def oai_record(n, title, lic, date="1929-11-01", media=(("hd", "mp4"), ("sd", "ogv")), extent="PT46S", deleted=False):
    head = f"<identifier>oai:openimages.eu:{n}</identifier><datestamp>2024-12-14T06:00:38Z</datestamp>"
    if deleted:
        return f'<record><header status="deleted">{head}</header></record>'
    files = "".join(f'<oi:medium format="{f}">https://www.openbeelden.nl/files/14/80/{n}.x.{e}</oi:medium>'
                    for f, e in media)
    return (f"<record><header>{head}<setSpec>beeldengeluid</setSpec></header><metadata>"
            '<oai_oi:oi xmlns:oai_oi="http://www.openbeelden.nl/feeds/oai/" xmlns:oi="http://www.openbeelden.nl/oai/">'
            f'<oi:title xml:lang="nl">{title}</oi:title><oi:subject xml:lang="nl">fietsen</oi:subject>'
            f'<oi:description xml:lang="nl">Kort filmfragment over {title}.</oi:description><oi:date>{date}</oi:date>'
            f"<oi:type>Moving Image</oi:type><oi:extent>{extent}</oi:extent>{files}"
            '<oi:medium format="thumbnail">/images/1/x.png</oi:medium>'
            f'<oi:attributionName xml:lang="nl">Polygoon / Beeld en Geluid</oi:attributionName>'
            f"<oi:license>{lic}</oi:license></oai_oi:oi></metadata></record>")


def oai_page(records, token="", total=0, error=""):
    tail = f'<resumptionToken cursor="0" completeListSize="{total}">{token}</resumptionToken>' if total else ""
    if error:
        return f'<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><error code="{error}">x</error></OAI-PMH>'
    return ('<?xml version="1.0" encoding="UTF-8"?><OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">'
            f"<ListRecords>{''.join(records)}{tail}</ListRecords></OAI-PMH>")


CCPD = "https://creativecommons.org/publicdomain/mark/1.0/"
OAI_PAGES = {
    "": oai_page([oai_record(1480524, "Opening passage", CCPD),
                  oai_record(2, "Natuur", "https://creativecommons.org/licenses/by-sa/3.0/nl/", "1961-05-01"),
                  oai_record(3, "Niet vrij", "https://example.org/rights")], "!f!u!s-beeldengeluid!oai_oi!100", 5),
    "!f!u!s-beeldengeluid!oai_oi!100": oai_page([
        oai_record(4, "Alleen webm", CCPD, media=(("hd", "webm"),)),
        oai_record(5, "Geen video", CCPD, media=())], "", 5)}


def loc_film(n, title, date, duration, **res):
    return {"id": f"http://www.loc.gov/item/{n}/", "title": title, "date": date, "access_restricted": False,
            "partof": ["national screening room", "catalog", "selections from the national film registry"],
            "subject": ["film noir"] if "hitch" in title else ["short films"], "contributor": ["lupino, ida"],
            "description": [f"About {title}."],
            "resources": [dict({"duration": duration, "video":
                                f"https://tile.loc.gov/storage-services/service/mbrs/ntscrm/{n}/{n}.mp4"}, **res)]}


LOC = {"pagination": {"of": 5}, "results": [
    loc_film("mbrs00047382", "The hitch-hiker", "1953", 4258),
    loc_film("mbrs00047798", "[May Irwin kiss]", "1896", 30),
    loc_film("mbrs9", "Not for download", "1950", 60, download_restricted=True),
    dict(loc_film("mbrs10", "Another collection", "1950", 60), partof=["catalog"]),
    {"id": "http://www.loc.gov/collections/x/rights/", "title": "Rights and Access", "resources": [],
     "partof": ["selections from the national film registry"]}]}


class Sites:
    """An opener for sources.web.Web: answers like the real sites and remembers what was asked."""

    def __init__(self):
        self.asked, self.down, self.oai = [], {}, dict(OAI_PAGES)

    def __call__(self, url, user_agent, timeout):
        self.asked.append(url)
        p = urllib.parse.urlsplit(url)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(p.query).items()}
        if p.hostname in self.down:
            got = self.down[p.hostname]
            if isinstance(got, Exception):
                raise got
            return got
        body = self._answer(p, q)
        if body is None:
            return 404, {}, b""
        return 200, {}, (body if isinstance(body, str) else json.dumps(body)).encode()

    def _answer(self, p, q):
        if p.hostname == "archive.org" and p.path == "/advancedsearch.php":
            if q["q"].count("(") != q["q"].count(")"):
                return {"error": "a structure was opened but not closed (group open at position 1)"}
            m = re.search(r"identifier:(\S+) OR", q["q"])
            docs = [{"identifier": k, "title": v["metadata"]["title"], "subject": v["metadata"].get("subject"),
                     "licenseurl": SEARCH_LICENSE.get(k, v["metadata"]["licenseurl"])}
                    for k, v in ARCHIVE.items() if not m or k == m.group(1)]
            return {"response": {"numFound": len(docs), "docs": docs[:int(q["rows"])]}}
        if p.hostname == "archive.org":
            return ARCHIVE.get(p.path.rsplit("/", 1)[-1], {})
        if p.hostname == "images-api.nasa.gov" and p.path == "/search":
            return {"collection": {"items": NASA, "metadata": {"total_hits": len(NASA)}}}
        if p.hostname == "images-api.nasa.gov":
            i = urllib.parse.unquote(p.path[len("/asset/"):])
            base = f"http://images-assets.nasa.gov/video/{i}/{i}"
            return {"collection": {"items": [{"href": base + e} for e in (
                "~orig.mp4", ".srt", "~large.mp4", "~medium.mp4", "~thumb.jpg")] +
                [{"href": f"http://images-assets.nasa.gov/video/{i}/metadata.json"}]}}
        if p.hostname == "www.openbeelden.nl":
            return self.oai.get(q.get("resumptionToken", "from" if "from" in q else ""),
                                oai_page([], error="noRecordsMatch"))
        if p.hostname == "www.loc.gov":
            return LOC
        return None
