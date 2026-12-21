"""
The virtual journeys: well-known real-world distances to row, one metre at a
time. Data only; blueprints/gamification.py does the progress maths.

Each journey has a total length and an ordered list of waypoints. Waypoints on
Earth carry lat/lon and are drawn on a real map. For routes that follow roads
or sea lanes the kilometre marks are worked out along the waypoints (straight
legs between them) and scaled so the last one equals the journey's real length.
Journeys with explicit km marks (the equator, the Moon) use those as given;
the Moon trip has no map.

Longitudes may run past 180 on purpose (the equator keeps heading east) so the
line on the map never jumps back across the world.
"""

from math import asin, cos, radians, sin, sqrt

# (name, emoji, lat, lon)  — or (name, emoji, None, None, km) for explicit-km, no-map waypoints.
_RAW = [
    {
        "key": "channel", "name": "English Channel", "icon": "⛴️", "banner": "🇬🇧→🇫🇷",
        "blurb": "Dover, England to Cap Gris-Nez, France · 34 km",
        "story": "The shortest sea crossing between Britain and France, through the busiest shipping lane in the world.",
        "total_km": 34, "map": True, "scene": "sea", "vehicle": "🚣",
        "waypoints": [
            ("Dover, England", "🇬🇧", 51.1279, 1.3134),
            ("Dover Strait shipping lanes", "🚢", 51.0050, 1.4650),
            ("Cap Gris-Nez, France", "🇫🇷", 50.8697, 1.5832),
        ],
    },
    {
        "key": "camino", "name": "Camino de Santiago", "icon": "🐚", "banner": "🇫🇷→🇪🇸",
        "blurb": "St-Jean-Pied-de-Port to Santiago de Compostela · 780 km",
        "story": "The Camino Francés, the most famous pilgrim route in the world, over the Pyrenees and across northern Spain.",
        "total_km": 780, "map": True, "scene": "walk", "vehicle": "🚶",
        "waypoints": [
            ("St-Jean-Pied-de-Port, France", "🇫🇷", 43.1631, -1.2373),
            ("Roncesvalles", "⛪", 43.0095, -1.3194),
            ("Pamplona", "🐂", 42.8125, -1.6458),
            ("Logroño", "🍷", 42.4627, -2.4449),
            ("Burgos Cathedral", "🏰", 42.3440, -3.6969),
            ("León", "🦁", 42.5987, -5.5671),
            ("Astorga", "🍫", 42.4585, -6.0556),
            ("Sarria", "🥾", 42.7761, -7.4128),
            ("Santiago de Compostela", "🐚", 42.8805, -8.5457),
        ],
    },
    {
        "key": "lejog", "name": "Land's End to John o'Groats", "icon": "🥾", "banner": "🏴󠁧󠁢󠁥󠁮󠁧󠁿→🏴󠁧󠁢󠁳󠁣󠁴󠁿",
        "blurb": "The length of Great Britain · 1,407 km",
        "story": "From the south-west tip of Cornwall to the far north of Scotland, Britain's classic end-to-end challenge.",
        "total_km": 1407, "map": True, "scene": "road", "vehicle": "🚴",
        "waypoints": [
            ("Land's End, Cornwall", "🌊", 50.0657, -5.7132),
            ("Exeter", "🏰", 50.7184, -3.5339),
            ("Bristol", "🌉", 51.4545, -2.5879),
            ("Birmingham", "🏭", 52.4862, -1.8904),
            ("Manchester", "🎸", 53.4808, -2.2426),
            ("Carlisle", "🧱", 54.8924, -2.9329),
            ("Glasgow", "🎨", 55.8642, -4.2518),
            ("Inverness", "🦕", 57.4778, -4.2247),
            ("John o'Groats", "🏁", 58.6373, -3.0689),
        ],
    },
    {
        "key": "atlantic", "name": "Row the Atlantic", "icon": "🌊", "banner": "🏝️→🏝️",
        "blurb": "La Gomera, Canary Islands to Antigua · 4,800 km",
        "story": "The classic ocean-rowing route, followed every winter by crews in the Atlantic Challenge, on the trade winds to the Caribbean.",
        "total_km": 4800, "map": True, "scene": "sea", "vehicle": "🚣",
        "waypoints": [
            ("San Sebastián, La Gomera", "🏝️", 28.0916, -17.1133),
            ("Out of sight of land", "🌊", 24.0, -30.0),
            ("Mid-Atlantic", "🐋", 22.0, -40.0),
            ("Into the trade winds", "🌬️", 20.0, -50.0),
            ("English Harbour, Antigua", "🏝️", 17.0071, -61.7640),
        ],
    },
    {
        "key": "transsiberian", "name": "Trans-Siberian Railway", "icon": "🚂", "banner": "🇷🇺→🌏",
        "blurb": "Moscow to Vladivostok · 9,289 km",
        "story": "The longest railway line in the world, crossing eight time zones from Europe to the Pacific.",
        "total_km": 9289, "map": True, "scene": "rail", "vehicle": "🚂",
        "waypoints": [
            ("Moscow, Red Square", "🏛️", 55.7558, 37.6173),
            ("Nizhny Novgorod", "🏰", 56.3269, 44.0059),
            ("Kazan", "🕌", 55.8304, 49.0661),
            ("Yekaterinburg, Europe meets Asia", "🗺️", 56.8389, 60.6057),
            ("Omsk", "❄️", 54.9885, 73.3242),
            ("Novosibirsk", "🎻", 55.0084, 82.9357),
            ("Krasnoyarsk, the Yenisei", "🌲", 56.0153, 92.8932),
            ("Irkutsk, Lake Baikal", "💧", 52.2870, 104.3050),
            ("Ulan-Ude", "🐫", 51.8272, 107.6064),
            ("Khabarovsk, the Amur", "🐅", 48.4802, 135.0719),
            ("Vladivostok", "⚓", 43.1155, 131.8855),
        ],
    },
    {
        "key": "capetocairo", "name": "Cape to Cairo", "icon": "🦁", "banner": "🇿🇦→🇪🇬",
        "blurb": "Cape Town to Cairo, the length of Africa · 10,200 km",
        "story": "From Table Mountain to the pyramids: the great north-south line through Africa.",
        "total_km": 10200, "map": True, "scene": "safari", "vehicle": "🛻",
        "waypoints": [
            ("Cape Town, Table Mountain", "⛰️", -33.9249, 18.4241),
            ("Johannesburg", "💎", -26.2041, 28.0473),
            ("Victoria Falls", "🌈", -17.9243, 25.8572),
            ("Lusaka", "🌍", -15.3875, 28.3228),
            ("Mbeya, Tanzania", "☕", -8.9094, 33.4608),
            ("Nairobi", "🦒", -1.2921, 36.8219),
            ("Addis Ababa", "🏔️", 9.0300, 38.7400),
            ("Khartoum, the Blue and White Nile meet", "🌊", 15.5007, 32.5599),
            ("Aswan", "🏺", 24.0889, 32.8998),
            ("Luxor", "🗿", 25.6872, 32.6396),
            ("Cairo, the Pyramids", "🔺", 30.0444, 31.2357),
        ],
    },
    {
        "key": "globe", "name": "Around the World", "icon": "🌍", "banner": "🌍",
        "blurb": "All the way round the equator · 40,075 km",
        "story": "One full lap of the Earth along the equator, from the Gulf of Guinea back to where you started.",
        "total_km": 40075, "map": True, "explicit_km": True, "scene": "sky", "vehicle": "✈️",
        "waypoints": [
            ("Gulf of Guinea, 0° 0°", "🧭", 0.0, 0.0, 0),
            ("Libreville, Gabon", "🌴", 0.39, 9.45, 1052),
            ("Kampala, Uganda", "🦍", 0.35, 32.58, 3627),
            ("Kismayo, Somalia", "🐪", -0.36, 42.55, 4737),
            ("Addu Atoll, Maldives", "🏝️", -0.69, 73.15, 8143),
            ("Padang, Sumatra", "🌋", -0.95, 100.35, 11171),
            ("Pontianak, Borneo", "🦧", 0.0, 109.34, 12172),
            ("Tarawa, Kiribati", "🐠", 1.45, 173.0, 19259),
            ("Galápagos Islands", "🐢", -0.74, 269.7, 30023),
            ("Quito, Ecuador", "🏔️", -0.18, 281.53, 31340),
            ("Macapá, Brazil, the Amazon mouth", "🌳", 0.03, 308.93, 34390),
            ("Back at the Gulf of Guinea", "🏁", 0.0, 360.0, 40075),
        ],
    },
    {
        "key": "moon", "name": "To the Moon", "icon": "🌕", "banner": "🌍→🌕",
        "blurb": "Earth to the Moon · 384,400 km",
        "story": "The long way up: past the edge of space, the space station and the satellites, all the way to the Moon.",
        "total_km": 384400, "map": False, "explicit_km": True, "scene": "space", "vehicle": "🚀",
        "waypoints": [
            ("Earth's surface", "🌍", None, None, 0),
            ("The edge of space (Kármán line)", "🚀", None, None, 100),
            ("International Space Station", "🛰️", None, None, 408),
            ("GPS satellites", "📡", None, None, 20200),
            ("Geostationary orbit", "📺", None, None, 35786),
            ("Halfway to the Moon", "🌗", None, None, 192200),
            ("Earth–Moon balance point (L1)", "⚖️", None, None, 326000),
            ("The Moon", "🌕", None, None, 384400),
        ],
    },
    {
        "key": "boatrace", "name": "The Boat Race", "icon": "🚣", "banner": "🏆",
        "blurb": "Putney to Mortlake, the University Boat Race course · 6.8 km",
        "story": "Four and a quarter miles of the Thames, rowed every spring by Oxford and Cambridge. Your first quick win.",
        "total_km": 6.8, "map": True, "scene": "sea", "vehicle": "🚣",
        "waypoints": [
            ("Putney Bridge, the start", "🏁", 51.4668, -0.2131),
            ("Craven Cottage", "⚽", 51.4750, -0.2217),
            ("Hammersmith Bridge", "🌉", 51.4887, -0.2300),
            ("Chiswick Eyot", "🌳", 51.4899, -0.2510),
            ("Barnes Bridge", "🚂", 51.4724, -0.2547),
            ("Mortlake, the finish", "🏆", 51.4686, -0.2670),
        ],
    },
    {
        "key": "windermere", "name": "Length of Windermere", "icon": "🏞️", "banner": "🏞️",
        "blurb": "Lakeside to Ambleside, England's longest lake · 18 km",
        "story": "From the quiet south end of the Lake District's biggest lake to the hills of Ambleside.",
        "total_km": 18, "map": True, "scene": "sea", "vehicle": "🚣",
        "waypoints": [
            ("Lakeside", "🚤", 54.2778, -2.9564),
            ("Belle Isle", "🏝️", 54.3688, -2.9393),
            ("Bowness-on-Windermere", "🍦", 54.3633, -2.9186),
            ("Wray Castle", "🏰", 54.3992, -2.9738),
            ("Waterhead, Ambleside", "⛰️", 54.4263, -2.9629),
        ],
    },
    {
        "key": "lochness", "name": "Loch Ness", "icon": "🦕", "banner": "🦕",
        "blurb": "Fort Augustus to Dores, the whole loch · 37 km",
        "story": "The length of Scotland's most famous loch. Keep an eye out for the monster.",
        "total_km": 37, "map": True, "scene": "sea", "vehicle": "🚣",
        "waypoints": [
            ("Fort Augustus", "🔒", 57.1456, -4.6808),
            ("Invermoriston", "🌲", 57.2186, -4.6431),
            ("Urquhart Castle", "🏰", 57.3243, -4.4423),
            ("Drumnadrochit, Nessie centre", "🦕", 57.3355, -4.4806),
            ("Dores", "🏁", 57.3925, -4.3315),
        ],
    },
    {
        "key": "marathon", "name": "The Marathon", "icon": "🏃", "banner": "🏃",
        "blurb": "Greenwich to The Mall, 26.2 miles · 42.2 km",
        "story": "The London Marathon course, past the Cutty Sark, Tower Bridge and Big Ben to the finish line.",
        "total_km": 42.195, "map": True, "scene": "road", "vehicle": "🏃",
        "waypoints": [
            ("Blackheath, the start", "🏁", 51.4651, 0.0083),
            ("Cutty Sark, Greenwich", "⛵", 51.4829, -0.0096),
            ("Tower Bridge", "🌉", 51.5055, -0.0754),
            ("Canary Wharf", "🏙️", 51.5054, -0.0235),
            ("Embankment and Big Ben", "🕰️", 51.5007, -0.1246),
            ("The Mall, the finish", "👑", 51.5014, -0.1419),
        ],
    },
    {
        "key": "brighton", "name": "London to Brighton", "icon": "🚴", "banner": "🏙️→🏖️",
        "blurb": "Big Ben to Brighton Pier, the classic bike ride · 87 km",
        "story": "Out of London, over the Downs by Ditchling Beacon and down to the sea.",
        "total_km": 87, "map": True, "scene": "road", "vehicle": "🚴",
        "waypoints": [
            ("Big Ben, London", "🕰️", 51.5007, -0.1246),
            ("Croydon", "🏙️", 51.3762, -0.0982),
            ("Crawley", "✈️", 51.1092, -0.1872),
            ("Haywards Heath", "🚉", 50.9993, -0.1068),
            ("Ditchling Beacon", "⛰️", 50.9047, -0.1167),
            ("Brighton Pier", "🎡", 50.8147, -0.1364),
        ],
    },
    {
        "key": "hadrian", "name": "Hadrian's Wall", "icon": "🧱", "banner": "🏴󠁧󠁢󠁥󠁮󠁧󠁿",
        "blurb": "Wallsend to Bowness-on-Solway, coast to coast · 135 km",
        "story": "Along the Roman frontier from the North Sea to the Solway Firth.",
        "total_km": 135, "map": True, "scene": "walk", "vehicle": "🚶",
        "waypoints": [
            ("Wallsend, Segedunum fort", "🏛️", 54.9869, -1.5313),
            ("Corbridge", "🏺", 54.9732, -2.0176),
            ("Housesteads Fort", "🧱", 55.0117, -2.3267),
            ("Birdoswald", "🏰", 54.9887, -2.6045),
            ("Carlisle", "🏴󠁧󠁢󠁥󠁮󠁧󠁿", 54.8924, -2.9329),
            ("Bowness-on-Solway", "🌊", 54.9526, -3.2133),
        ],
    },
    {
        "key": "thames", "name": "The Thames Path", "icon": "🌳", "banner": "🌳→🌊",
        "blurb": "The source to the Thames Barrier · 294 km",
        "story": "Follow England's most famous river from a Cotswold field through Oxford, Windsor and London to the sea.",
        "total_km": 294, "map": True, "scene": "walk", "vehicle": "🚶",
        "waypoints": [
            ("Thames Head, the source", "💧", 51.6674, -2.0215),
            ("Cricklade", "🌾", 51.6446, -1.8574),
            ("Oxford", "🎓", 51.7520, -1.2577),
            ("Reading", "🎶", 51.4543, -0.9781),
            ("Henley-on-Thames", "🚣", 51.5360, -0.9019),
            ("Windsor Castle", "👑", 51.4839, -0.6044),
            ("Hampton Court", "🏰", 51.4037, -0.3375),
            ("London Eye", "🎡", 51.5033, -0.1196),
            ("Thames Barrier", "🌊", 51.4970, 0.0371),
        ],
    },
]


def _haversine_km(lat1, lon1, lat2, lon2):
    p1, p2 = radians(lat1), radians(lat2)
    a = sin((p2 - p1) / 2) ** 2 + cos(p1) * cos(p2) * sin(radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * asin(sqrt(a))


def _build(raw: dict) -> dict:
    j = {k: v for k, v in raw.items() if k != "waypoints"}
    total = raw["total_km"]
    wps = raw["waypoints"]
    if raw.get("explicit_km"):
        marks = [w[4] for w in wps]
    else:
        legs = [0.0]
        for a, b in zip(wps, wps[1:]):
            legs.append(legs[-1] + _haversine_km(a[2], a[3], b[2], b[3]))
        scale = total / legs[-1] if legs[-1] else 1
        marks = [round(x * scale, 1) for x in legs]
        marks = [int(m) if float(m).is_integer() else m for m in marks]
        marks[-1] = total
    j["waypoints"] = [
        {"km": m, "name": w[0], "emoji": w[1], **({"lat": w[2], "lon": w[3]} if w[2] is not None else {})}
        for w, m in zip(wps, marks)
    ]
    j["total_m"] = int(round(total * 1000))
    return j


JOURNEYS = sorted((_build(r) for r in _RAW), key=lambda j: j["total_km"])
JOURNEYS_BY_KEY = {j["key"]: j for j in JOURNEYS}
