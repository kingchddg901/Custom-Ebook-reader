"""What is missing from the big series, against the published canon.

The companion to tools/series_gaps.py, which answers the cheap question (is anything
missing from the MIDDLE of what I have?). This answers the expensive one: does what I
have run to the end of what was published? That cannot be derived from the shelf, so
the canon below was read off publishers' and reference pages on 2026-11-20 and is
pinned here with its provenance.

CONFIDENCE is recorded per series and printed with the result, because it is not even.
Some lists were read verbatim off the page; others came back as a model summary of a
truncated page, and one source says outright that it is incomplete. A gap list that
hides which is which invites you to buy a book you own or skip one you do not.

Matching is strict and two-stage: the title must match the filename's own title segment,
first inside the series' own folders, then anywhere in the library. A book filed in an
unexpected place is reported as found-elsewhere rather than missing.

Read-only.

    python tools/canon_gaps.py [--md PATH]
"""
import json
import re
import sys
import urllib.request

# series -> (confidence, note, [folder context substrings], [(sub, title, year)])
CANON = {
    "Xanth": ("high", "Wikipedia Xanth page, novels table read verbatim; page edited "
              "10 Jul 2026 and states 49 published novels.",
              ["xanth"],
              [("", t, y) for t, y in [
                  ("A Spell for Chameleon", 1977), ("The Source of Magic", 1979),
                  ("Castle Roogna", 1979), ("Centaur Aisle", 1981),
                  ("Ogre, Ogre", 1982), ("Night Mare", 1983),
                  ("Dragon on a Pedestal", 1983), ("Crewel Lye", 1985),
                  ("Golem in the Gears", 1986), ("Vale of the Vole", 1987),
                  ("Heaven Cent", 1988), ("Man from Mundania", 1989),
                  ("Isle of View", 1990), ("Question Quest", 1991),
                  ("The Color of Her Panties", 1992), ("Demons Don't Dream", 1993),
                  ("Harpy Thyme", 1994), ("Geis of the Gargoyle", 1995),
                  ("Roc and a Hard Place", 1995), ("Yon Ill Wind", 1996),
                  ("Faun & Games", 1997), ("Zombie Lover", 1998),
                  ("Xone of Contention", 1999), ("The Dastard", 2000),
                  ("Swell Foop", 2001), ("Up in a Heaval", 2002),
                  ("Cube Route", 2003), ("Currant Events", 2004),
                  ("Pet Peeve", 2005), ("Stork Naked", 2006),
                  ("Air Apparent", 2007), ("Two to the Fifth", 2008),
                  ("Jumper Cable", 2009), ("Knot Gneiss", 2010),
                  ("Well-Tempered Clavicle", 2011), ("Luck of the Draw", 2012),
                  ("Esrever Doom", 2013), ("Board Stiff", 2013),
                  ("Five Portraits", 2014), ("Isis Orb", 2016),
                  ("Ghost Writer in the Sky", 2017), ("Fire Sail", 2019),
                  ("Jest Right", 2020), ("Skeleton Key", 2021),
                  ("A Tryst of Fate", 2021), ("Six Crystal Princesses", 2022),
                  ("Apoca Lips", 2023), ("Three Novel Nymphs", 2025),
                  ("Knickelpede Knight", 2026)]]),

    "Dragonriders of Pern": ("high", "Wikipedia Pern pages, publication list verbatim. "
                             "Both pages stop at Dragon's Code (2018) and nothing newer "
                             "is listed.",
                             ["pern"],
                             [("", "Dragonflight", 1968), ("", "Dragonquest", 1971),
                              ("", "The White Dragon", 1978), ("", "Dragonsong", 1976),
                              ("", "Dragonsinger", 1977), ("", "Dragondrums", 1979),
                              ("", "Moreta", 1983), ("", "Nerilka's Story", 1986),
                              ("", "Dragonsdawn", 1988),
                              ("", "The Renegades of Pern", 1989),
                              ("", "All the Weyrs of Pern", 1991),
                              ("", "The Chronicles of Pern", 1993),
                              ("", "The Dolphins of Pern", 1994),
                              ("", "Dragonseye", 1996),
                              ("", "The Masterharper of Pern", 1998),
                              ("", "The Skies of Pern", 2001),
                              ("collection", "A Gift of Dragons", 2002),
                              ("", "Dragon's Kin", 2003), ("", "Dragonsblood", 2005),
                              ("", "Dragon's Fire", 2006), ("", "Dragon Harper", 2007),
                              ("", "Dragonheart", 2008), ("", "Dragongirl", 2010),
                              ("", "Dragon's Time", 2011), ("", "Sky Dragons", 2012),
                              ("Gigi McCaffrey", "Dragon's Code", 2018)]),

    "The Wheel of Time": ("high", "Wikipedia Wheel of Time; sidebar and summary agree.",
                          ["wheel of time"],
                          [("prequel", "New Spring", 2004),
                           ("", "The Eye of the World", 1990), ("", "The Great Hunt", 1990),
                           ("", "The Dragon Reborn", 1991), ("", "The Shadow Rising", 1992),
                           ("", "The Fires of Heaven", 1993), ("", "Lord of Chaos", 1994),
                           ("", "A Crown of Swords", 1996), ("", "The Path of Daggers", 1998),
                           ("", "Winter's Heart", 2000), ("", "Crossroads of Twilight", 2003),
                           ("", "Knife of Dreams", 2005), ("", "The Gathering Storm", 2009),
                           ("", "Towers of Midnight", 2010), ("", "A Memory of Light", 2013)]),

    "Safehold": ("high", "Wikipedia Safehold read in full. Ten books, latest 2019; the "
                 "page does not say whether the series is finished.",
                 ["safehold"],
                 [("", "Off Armageddon Reef", 2007), ("", "By Schism Rent Asunder", 2008),
                  ("", "By Heresies Distressed", 2009), ("", "A Mighty Fortress", 2010),
                  ("", "How Firm a Foundation", 2011),
                  ("", "Midst Toil and Tribulation", 2012),
                  ("", "Like a Mighty Army", 2014),
                  ("", "Hell's Foundations Quiver", 2015),
                  ("", "At the Sign of Triumph", 2016),
                  ("", "Through Fiery Trials", 2019)]),

    "Honorverse": ("medium", "Wikipedia Honorverse. The main 1-14 list was read "
                   "verbatim; the sub-series and anthologies came from a model summary "
                   "of a truncated page, and two summaries disagreed on parts of the "
                   "anthology list. Worth a second look before buying the anthologies.",
                   ["honorverse", "honor harrington", "manticore", "star kingdom"],
                   [("Main", "On Basilisk Station", 1992),
                    ("Main", "The Honor of the Queen", 1993),
                    ("Main", "The Short Victorious War", 1994),
                    ("Main", "Field of Dishonor", 1994), ("Main", "Flag in Exile", 1995),
                    ("Main", "Honor Among Enemies", 1996), ("Main", "In Enemy Hands", 1997),
                    ("Main", "Echoes of Honor", 1998), ("Main", "Ashes of Victory", 2000),
                    ("Main", "War of Honor", 2002), ("Main", "At All Costs", 2005),
                    ("Main", "Mission of Honor", 2010), ("Main", "A Rising Thunder", 2012),
                    ("Main", "Uncompromising Honor", 2018),
                    ("Saganami Island", "The Shadow of Saganami", 2004),
                    ("Saganami Island", "Storm from the Shadows", 2009),
                    ("Saganami Island", "Shadow of Freedom", 2013),
                    ("Saganami Island", "Shadow of Victory", 2016),
                    ("Crown of Slaves", "Crown of Slaves", 2003),
                    ("Crown of Slaves", "Torch of Freedom", 2009),
                    ("Crown of Slaves", "Cauldron of Ghosts", 2014),
                    ("Crown of Slaves", "To End in Fire", 2021),
                    ("Manticore Ascendant", "A Call to Duty", 2014),
                    ("Manticore Ascendant", "A Call to Arms", 2015),
                    ("Manticore Ascendant", "A Call to Vengeance", 2018),
                    ("Manticore Ascendant", "A Call to Insurrection", 2022),
                    ("Anthology", "More Than Honor", 1998),
                    ("Anthology", "Worlds of Honor", 1999),
                    ("Anthology", "Changer of Worlds", 2001),
                    ("Anthology", "The Service of the Sword", 2003),
                    ("Anthology", "In Fire Forged", 2011),
                    ("Anthology", "Beginnings", 2013),
                    ("Anthology", "What Price Victory", 2023),
                    ("Other", "Toll of Honor", 2024)]),

    # Re-read 2026-11-20 at Chris's request, after the first pass had to stop at a
    # truncated page. Confidence is high now because the SOURCE improved, not because
    # the number did: the publications table was read VERBATIM end to end this time,
    # where the Nicci Chronicles and Children of D'Hara had previously come from a
    # model summary of the half that would not load -- and that summary turned out to
    # carry three errors the table contradicts (Stone of Tears 1996, Siege of Stone
    # 2018, and a book it called "Hateful Ways").
    #
    # Unlike the 1632 page, this one makes no claim to be incomplete; its maintenance
    # banners are about plot-summary length and fan tone. The canon is also CLOSED --
    # Goodkind died 2020-09-17, confirmed by SFWA, Locus, Publishers Weekly and Tor --
    # so unlike a living author's list this one cannot quietly grow. The obituaries
    # independently give "21 installments", last being Heart of Black Ice (Jan 2020),
    # which is the same count the table yields.
    #
    # ISFDB would have been the second structured source, above all for short fiction
    # in other people's anthologies, which a Wikipedia publications table need not
    # list. It returns 403 to automated fetches, so that corroboration is MISSING and
    # this rests on one source plus obituary arithmetic. The one anthology appearance
    # found by search is Debt of Bones, in Legends (ed. Silverberg, 1998), already
    # listed below.
    "Sword of Truth": ("high", "Wikipedia 'The Sword of Truth', publications table read "
                       "verbatim 2026-11-20: 21 novels and six novellas, 27 works. The "
                       "27th is The Law of Nines, which the page counts in the total but "
                       "files under 'Further works' as a 'Far Future Sequel' and leaves "
                       "out of the series' own chronology -- the page never states it is "
                       "part of the 21, so whether it belongs is the SOURCE'S ambiguity, "
                       "not a decision made here. It is listed, and the matcher's second "
                       "stage finds the copy already on the shelf in Goodkind's "
                       "standalone folder, so it is not reported as a gap. Not "
                       "corroborated against "
                       "ISFDB, which refuses automated fetches (403), so anthology short "
                       "fiction is the one shape this could still be missing.",
                       # Deliberately NOT ["sword of truth", "terry goodkind"]. Adding
                       # the second looked sensible and was dead: ablating it did not
                       # move the count, because the matcher's stage two already
                       # searches the whole library. Keeping it out also preserves the
                       # signal that The Law of Nines is shelved outside the series,
                       # which is true and worth seeing.
                       ["sword of truth"],
                       [("Original", "Wizard's First Rule", 1994),
                        ("Original", "Stone of Tears", 1995),
                        ("Original", "Blood of the Fold", 1996),
                        ("Original", "Temple of the Winds", 1997),
                        ("Original", "Soul of the Fire", 1999),
                        ("Original", "Faith of the Fallen", 2000),
                        ("Original", "The Pillars of Creation", 2001),
                        ("Original", "Naked Empire", 2003),
                        ("Original", "Chainfire", 2005), ("Original", "Phantom", 2006),
                        ("Original", "Confessor", 2007),
                        ("Novella", "Debt of Bones", 1998),
                        ("Novella", "The First Confessor", 2012),
                        ("Richard and Kahlan", "The Omen Machine", 2011),
                        ("Richard and Kahlan", "The Third Kingdom", 2013),
                        ("Richard and Kahlan", "Severed Souls", 2014),
                        ("Richard and Kahlan", "Warheart", 2015),
                        ("Nicci Chronicles", "Death's Mistress", 2017),
                        ("Nicci Chronicles", "Shroud of Eternity", 2018),
                        # 2019 per the table; the body text of the same page says
                        # 31 December 2018. One day apart across a year boundary.
                        ("Nicci Chronicles", "Siege of Stone", 2019),
                        ("Nicci Chronicles", "Heart of Black Ice", 2020),
                        ("Children of D'Hara", "The Scribbly Man", 2019),
                        ("Children of D'Hara", "Hateful Things", 2019),
                        ("Children of D'Hara", "Wasteland", 2019),
                        ("Children of D'Hara", "Witch's Oath", 2020),
                        ("Children of D'Hara", "Into Darkness", 2020),
                        # Set on Earth 1,000 years later. Shelved as a Goodkind
                        # standalone rather than in the series, which is why
                        # "terry goodkind" is one of the folder contexts above.
                        ("Far future sequel", "The Law of Nines", 2009)]),

    "1632 - Ring of Fire": ("high", "The PUBLISHER'S OWN list this time, not Wikipedia: "
                            "author.1632magazine.com's '1632 Books by Publication "
                            "Date', read in full on 2026-11-20. It supersedes the "
                            "Wikipedia list, which "
                            "carried maintenance tags and said outright it was not "
                            "exhaustive. Two things it still does NOT cover, by its own "
                            "statement: the individual magazine issues (102 Grantville "
                            "Gazette issues 2004-2022, plus Eric Flint's 1632 & Beyond) "
                            "as opposed to the nine numbered Gazette anthologies, and "
                            "the Baen eARCs. Storyline threads come from the same "
                            "site's 'Storyline Reading Order' page. Titles under 'out "
                            "of print' in the full list are the site's own 'Not Currently "
                            "Available' and 'No Longer Available' headings -- they are "
                            "part of the series but cannot be bought, so they are not "
                            "a shopping list.",
                            ["1632", "grantville", "ring of fire"],
                            [
                                ("Main line", "1632", 2000),
                                ("Main line", "1633", 2003),
                                ("Main line", "1634: The Baltic War", 2007),
                                ("Main line", "1635: The Eastern Front", 2010),
                                ("Main line", "1636: The Saxon Uprising", 2011),
                                ("Main line", "1636: The Ottoman Onslaught", 2017),
                                ("Main line", "1637: The Polish Maelstrom", 2019),
                                ("Main line", "1637: The Transylvanian Decision", 2022),

                                ("Ring of Fire anthologies", "Ring of Fire", 2003),
                                ("Ring of Fire anthologies", "Ring of Fire II", 2008),
                                ("Ring of Fire anthologies", "Ring of Fire III", 2011),
                                ("Ring of Fire anthologies", "Ring of Fire IV", 2016),

                                ("Grantville Gazette", "Grantville Gazette", 2004),
                                ("Grantville Gazette", "Grantville Gazette II", 2005),
                                ("Grantville Gazette", "Grantville Gazette III", 2007),
                                ("Grantville Gazette", "Grantville Gazette IV", 2008),
                                ("Grantville Gazette", "Grantville Gazette V", 2009),
                                ("Grantville Gazette", "Grantville Gazette VI", 2012),
                                ("Grantville Gazette", "Grantville Gazette VII", 2015),
                                ("Grantville Gazette", "Grantville Gazette VIII", 2018),
                                ("Grantville Gazette", "Grantville Gazette IX", 2021),

                                ("Germany", "1634: The Ram Rebellion", 2006),
                                ("Germany", "1634: The Bavarian Crisis", 2007),
                                ("Germany", "1635: The Dreeson Incident", 2008),
                                ("Germany", "1635: The Tangled Web", 2009),
                                ("Germany", "1636: The Devil's Opera", 2013),
                                ("Germany", "1635: The Wars for the Rhine", 2016),
                                ("Germany", "The Marshalls", 2026),
                                ("Germany", "Up-Time Pride and Down-Time Prejudice", 2026),

                                ("British Isles", "1635: A Parcel of Rogues", 2016),
                                # On the storyline page but NOT on the publication-date
                                # page, so the site gives it no year. Listed because the
                                # site puts it in a thread; flagged because the two
                                # pages disagree about it existing.
                                ("British Isles", "1635: The Weaver's Code",
                                 "no year on the publisher's list"),

                                ("Italy and the Papal States", "1634: The Galileo Affair", 2004),
                                ("Italy and the Papal States", "1635: The Cannon Law", 2006),
                                ("Italy and the Papal States", "1635: The Papal Stakes", 2012),
                                ("Italy and the Papal States", "1636: The Vatican Sanction", 2017),

                                ("France", "1636: The Cardinal Virtues", 2015),
                                ("France", "The Trouble with Huguenots", 2024),
                                ("France", "Legions of Pestilence", 2024),
                                ("France", "1637: The French Correction", 2025),

                                ("The Americas - Caribbean", "1636: Commander Cantrell in the West Indies", 2014),
                                ("The Americas - Caribbean", "1637: No Peace Beyond the Line", 2020),
                                ("The Americas - Caribbean", "1636: Calabar's War", 2021),

                                ("The Americas - North America", "1636: The Atlantic Encounter", 2020),
                                ("The Americas - North America", "1637: The Coast of Chaos", 2021),
                                ("The Americas - North America", "Fire on the Rio Grande", 2026),

                                ("The Far East", "1636: Seas of Fortune", 2014),
                                ("The Far East", "The Chrysanthemum, the Cross, and the Dragon", 2018),
                                ("The Far East", "1636: The China Venture", 2019),
                                ("The Far East", "1637: The Pacific Initiative", 2025),

                                ("India", "1636: Mission to the Mughals", 2017),
                                ("India", "1637: The Peacock Throne", 2021),
                                ("India", "No Ship for Tranquebar", 2026),
                                ("India", "1637: Pilgrim's Passage", 2026),

                                ("Russia", "1636: The Kremlin Games", 2012),
                                ("Russia", "1637: The Volga Rules", 2018),
                                ("Russia", "1638: The Sovereign States", 2023),

                                ("Miroslava Holmes", "A Holmes for the Czar", 2020),
                                ("Miroslava Holmes", "Two Cases for the Czar", 2020),
                                ("Miroslava Holmes", "A Mission for the Czar", 2022),
                                ("Miroslava Holmes", "A Diogenes Club for the Czar", 2023),

                                ("The Barbie Consortium", "1636: The Barbie Consortium", 2014),
                                ("The Barbie Consortium", "1636: The Viennese Waltz", 2014),
                                ("The Barbie Consortium", "Bartley's Man", 2016),

                                ("Humorous and misc.", "1635: Music and Murder", 2013),
                                ("Humorous and misc.", "1636: The Chronicles of Dr. Gribbleflotz", 2016),
                                ("Humorous and misc.", "1637: Dr. Gribbleflotz and the Soul of Stoner", 2021),
                                ("Humorous and misc.", "A Matter of Security", 2024),
                                ("Humorous and misc.", "Missions of Security", 2024),
                                ("Humorous and misc.", "Security Threats", 2024),
                                ("Humorous and misc.", "Security Solutions", 2024),
                                ("Humorous and misc.", "Things Could be Worse", 2024),
                                ("Humorous and misc.", "The Unexpected Sales Rep", 2024),
                                ("Humorous and misc.", "Designed to Fail", 2024),
                                ("Humorous and misc.", "The Private Casefiles of Archie Gottesfreund", 2024),
                                ("Humorous and misc.", "Letters from Gronow", 2025),
                                ("Humorous and misc.", "Magdeburg Noir", 2025),
                                ("Humorous and misc.", "The Muse of Music", 2025),
                                ("Humorous and misc.", "Essen Steel", 2025),
                                ("Humorous and misc.", "Essen Defiant", 2025),
                                ("Humorous and misc.", "Mrs. Flannery's Flowers", 2025),
                                ("Humorous and misc.", "Saving the Dodo", 2026),
                                ("Humorous and misc.", "Gourmets of Grantville", 2026),
                                ("Humorous and misc.", "Red Shield", 2026),

                                ("Thread not stated", "1636: Flight of the Nightingales", 2019),

                                ("Assiti Shards - sister series", "Time Spike", 2008),
                                ("Assiti Shards - sister series", "The Alexander Inheritance", 2017),
                                ("Assiti Shards - sister series", "The Macedonian Hazard", 2021),
                                ("Assiti Shards - sister series", "The Sicilian Coil", 2021),
                                ("Assiti Shards - sister series", "The Crossing", 2022),
                                ("Assiti Shards - sister series", "An Angel Called Peterbilt", 2024),
                                ("Assiti Shards - sister series", "The Carthaginian Crisis", 2024),
                                ("Assiti Shards - sister series", "Time Spike: The Mysterious Mesa", 2026),
                                ("Assiti Shards - sister series", "Time Spike: The First Cavalry of the Cretaceous", 2026),

                                ("Out of print - cannot be bought", "The Danish Scheme", 2013),
                                ("Out of print - cannot be bought", "Josaeph Hanauer", 2013),
                                ("Out of print - cannot be bought", "Love and Chemistry", 2017),
                                ("Out of print - cannot be bought", "The Battle for Newfoundland", 2018),
                                ("Out of print - cannot be bought", "I want to Be Your Hero", 2018),
                                ("Out of print - cannot be bought", "Monster Society", 2018),
                                ("Out of print - cannot be bought", "Turn Your Radio On", 2018),
                                ("Out of print - cannot be bought", "The Persistence of Dreams", 2018),
                                ("Out of print - cannot be bought", "The Hunt for the Red Cardinal", 2018),
                                ("Out of print - cannot be bought", "The Legend of Jimmy Dick", 2019),
                                ("Out of print - cannot be bought", "Red Son: Not Without Honor", 2020),
                                ("Out of print - cannot be bought", "Tales From the Mermaid & Tiger: Engines of Change", 2020),
                                ("Out of print - cannot be bought", "The Grantville Inquisitor", 2021),
                                ("Out of print - cannot be bought", "The Horsewoman", 2021),
                            ]),
}

SOURCES = [
    "https://en.wikipedia.org/wiki/Xanth",
    "https://en.wikipedia.org/wiki/Dragonriders_of_Pern",
    "https://en.wikipedia.org/wiki/List_of_Pern_books",
    "https://en.wikipedia.org/wiki/The_Wheel_of_Time",
    "https://en.wikipedia.org/wiki/Honorverse",
    "https://en.wikipedia.org/wiki/Safehold",
    "https://en.wikipedia.org/wiki/The_Sword_of_Truth  (publications table read verbatim "
    "2026-11-20; 27 works. ISFDB refused with 403, so it is uncorroborated)",
    "https://author.1632magazine.com/canon-continuity/1632-books-by-publication-date/  (1632, the list used)",
    "https://author.1632magazine.com/canon-continuity/reading-order-small-bites/  (1632, storyline threads)",
    "https://en.wikipedia.org/wiki/1632_series  (1632, SUPERSEDED - said itself it was not exhaustive)",
]


# series -> (date, the ruling). A closed series is still CHECKED and still COUNTED --
# the canon list above is not touched -- but its missing titles are reported as excluded
# by decision instead of as a gap list. Without this every re-run resurrects what was
# already settled, and the only defence is remembering, which is not one.
#
# `--show-closed` prints the full list anyway, so nothing here is lost or unreviewable.
CLOSED = {
    "1632 - Ring of Fire": (
        "2026-11-20",
        "Closed at Chris's request: \"close out the 1632 set, i am good where i am\". "
        "The shelf has the complete main line -- all eight, 1632 through The "
        "Transylvanian Decision -- plus the Italian and Russian threads whole. What is "
        "left is breadth, not spine: mostly Ring of Fire Press novellas and the "
        "sister-series Assiti Shards books. Not a gap any more; a boundary."),
}


def norm(s):
    s = s.lower().replace("&", "and")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def title_segment(title):
    """The book's own title, out of a shelf title that may carry a prefix."""
    t = re.sub(r"^\s*\d+[A-Za-z]?\s*-\s*", "", title)
    return t.split(" - ")[0].strip()


ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7,
         "viii": 8, "ix": 9, "x": 10, "xi": 11, "xii": 12}


def volume_key(s):
    """Title with its volume number made explicit and numeric.

    "Grantville Gazette Volume I" and "Grantville Gazette" are the same book, and
    nothing in a plain string comparison can see that: one spells the volume out, the
    other leaves the first volume implicit. Without this the whole Gazette run read as
    missing while five volumes sat on the shelf.

    An unnumbered title becomes volume 1, which keeps "Ring of Fire" apart from "Ring
    of Fire II" rather than collapsing them.
    """
    t = norm(s)
    # No regex here on purpose: a word-boundary escape written through a shell
    # heredoc arrived as a literal backspace and matched nothing. Filtering
    # tokens needs no escapes, so nothing can be eaten in transit.
    toks = [x for x in t.split() if x not in ("volume", "vol")]
    if len(toks) > 1 and toks[-1] in ROMAN:
        return " ".join(toks[:-1]) + " " + str(ROMAN[toks[-1]])
    if len(toks) > 1 and toks[-1].isdigit():
        return " ".join(toks[:-1]) + " " + toks[-1]
    return t + " 1"


def matches(canon, shelf_title):
    """Strict both ways: equal, or the shelf title extends the canon one with a
    subtitle or alternate title in brackets. "Dragonseye (Red Star Rising)" is the
    same book; "Beyond World's End" is not "Beyond"."""
    c = norm(canon)
    for cand in (norm(shelf_title), norm(title_segment(shelf_title))):
        if cand == c:
            return True
        if cand.startswith(c + " ") and re.match(r"^[\(\[:]", shelf_title[len(canon):].strip() or "x"):
            return True
    # the shelf may carry the longer form: "Moreta - Dragonlady of Pern" for "Moreta"
    if norm(title_segment(shelf_title)) == c:
        return True
    if volume_key(canon) == volume_key(title_segment(shelf_title)):
        return True
    return False


def shelf_names(b):
    """Every name a book answers to: its shelf title AND its filename.

    The shelf title comes from the epub's embedded metadata, and on a book downloaded
    from a sharing site that is whoever uploaded it. Three of tonight's imports landed
    as "Manticore Ascendent 04 A Call to Insurrection" (their typo), "Saganami 3 -
    Shadow of Freedom" and "Shadow of Victory (Honor Harrington Book 19)" -- all three
    sat on the shelf and all three read as MISSING, which is the direction that costs
    money: you go and buy what you already own.

    The filename is ours and follows the library's own convention, so it is the more
    reliable of the two. Both are tried.
    """
    yield b.get("title") or ""
    rel = b.get("rel") or ""
    if not rel:
        return
    base = rel.replace("/", chr(92)).split(chr(92))[-1]
    if base.lower().endswith(".epub"):
        base = base[:-5]
    yield base

    # A title that contains " - " defeats the split in title_segment, which takes the
    # FIRST segment. The 1632 books are filed as "14 - 1635 - The Papal Stakes - Eric
    # Flint", so that segment is "1635" and the book reads as missing while sitting on
    # the shelf. Drop the leading volume number and the trailing author instead, which
    # leaves the title whole however many dashes are inside it.
    body = re.sub(r"^" + chr(92) + "s*" + chr(92) + "d+[A-Za-z]?" + chr(92) +
                  "s*-" + chr(92) + "s*", "", base)
    segs = body.split(" - ")
    if len(segs) > 1:
        whole = " - ".join(segs[:-1]).strip()
        if whole:
            yield whole
            # "(ARC)" and "(eARC)" mark an advance copy, not a different book.
            bare = re.sub(r"" + chr(92) + "([^)]*" + chr(92) + ")", "", whole).strip()
            if bare and bare != whole:
                yield bare


def main(argv):
    show_closed = "--show-closed" in argv
    base = "http://127.0.0.1:8787"
    try:
        with urllib.request.urlopen(base + "/api/library") as r:
            lib = json.load(r)
    except Exception as ex:
        print("Could not reach the reader at %s (%s)" % (base, ex))
        return 2
    books = lib["books"]

    lines = []
    w = lines.append
    w("# What is missing from the big series")
    w("")
    w("Checked %s against the published canon on 2026-11-20." % lib["counts"]["books"]
      + " Confidence is stated per series and is not the same for all of them.")
    w("")

    summary = []
    for series, (conf, note, ctxs, canon) in CANON.items():
        mine = [b for b in books
                if any(c in norm(b.get("series") or "") for c in ctxs)]
        missing, elsewhere = [], []
        for sub, title, year in canon:
            if any(matches(title, n) for b in mine for n in shelf_names(b)):
                continue
            other = next((b for b in books
                          if any(matches(title, n) for n in shelf_names(b))), None)
            if other:
                elsewhere.append((sub, title, year, other.get("series") or "?"))
            else:
                missing.append((sub, title, year))
        closed = CLOSED.get(series)
        summary.append((series, len(canon) - len(missing), len(canon), len(missing),
                        conf, "closed %s" % closed[0] if closed else "open"))

        w("## %s%s" % (series, " - closed" if closed else ""))
        w("")
        w("Have **%d of %d**. Confidence in the canon list: **%s**."
          % (len(canon) - len(missing), len(canon), conf))
        w("")
        w("> %s" % note)
        w("")
        # What the gap list shows. For a closed series it is empty unless asked for --
        # but `missing` itself is left alone, so "nothing missing" can never be printed
        # over a ruling that excluded 77 titles.
        listed = missing
        if closed and missing:
            oop = [m for m in missing if m[0].startswith("Out of print")]
            w("**Closed %s.** %s" % (closed[0], closed[1]))
            w("")
            w("%d titles are EXCLUDED BY THIS RULING, not missing: %d that could be "
              "bought and %d the publisher lists as out of print. They are still "
              "checked and still counted above, so the have-of-total line stays "
              "honest; they are simply not a shopping list. `--show-closed` prints "
              "them." % (len(missing), len(missing) - len(oop), len(oop)))
            w("")
            if show_closed:
                w("Listed below because `--show-closed` was passed.")
                w("")
            else:
                listed = []
        if not missing:
            w("Nothing missing.")
            w("")
        elif listed:
            subs = []
            for s_, _t, _y in missing:
                if s_ not in subs:
                    subs.append(s_)
            for s_ in subs:
                rows = [r for r in missing if r[0] == s_]
                w("**%s** (%d)" % (s_ or "missing", len(rows)))
                w("")
                for _s, title, year in rows:
                    w("- %s (%s)" % (title, year))
                w("")
        if elsewhere:
            w("Found, but shelved under another series:")
            w("")
            for _s, title, year, where in elsewhere:
                w("- %s (%s) - in `%s`" % (title, year, where))
            w("")

    head = ["| series | have | of | missing | confidence | status |",
            "|---|---|---|---|---|---|"]
    for s, have, tot, miss, conf, status in summary:
        # A closed series' count goes in brackets: it is a measurement, not an
        # outstanding job, and a bare bold number reads as the second one.
        if miss and status != "open":
            n = "(%d)" % miss
        else:
            n = "**%d**" % miss
        head.append("| %s | %d | %d | %s | %s | %s |"
                    % (s, have, tot, n, conf, status))
    lines[3:3] = head + [""]

    w("## What is still open")
    w("")
    opens = [r for r in summary if r[5] == "open" and r[3]]
    if not opens:
        w("Nothing. Every series checked here is either complete or closed by decision.")
    else:
        w("Closing 1632 decides 1632 and nothing else. These are untouched by it:")
        w("")
        for s_, have, tot, miss, conf, _st in opens:
            w("- **%s** - %d of %d, %d missing, canon confidence %s."
              % (s_, have, tot, miss, conf))
        w("")
        w("Sword of Truth no longer has a soft floor. It was re-read in full on")
        w("2026-11-20 at Chris's request, after the first pass had to stop at a")
        w("truncated page: 27 works, 21 novels and six novellas, and the one title")
        w("the short list had missed is The Law of Nines, which was already on the")
        w("shelf under Goodkind's standalone folder. The gap there was in the list,")
        w("not the library.")
        w("")
        w("What that re-read could NOT do is corroborate against ISFDB, which refuses")
        w("automated fetches. So this rests on one source plus obituary arithmetic,")
        w("and short fiction in other people's anthologies is the shape it could")
        w("still be missing. Goodkind died in 2020, so at least the list cannot grow.")
    w("")
    w("## Sources")
    w("")
    for u in SOURCES:
        w("- %s" % u)
    w("")
    w("All of these were read on 2026-11-20. Where a page was truncated and the rest")
    w("came back as a model summary rather than page text, the series is marked medium")
    w("or low confidence above.")
    w("")
    w("1632 is the one series checked against its PUBLISHER rather than Wikipedia, whose")
    w("page said outright that its own list was not exhaustive. Even the publisher's list")
    w("stops short of two things, by its own statement: the individual magazine issues")
    w("(102 Grantville Gazette issues between 2004 and 2022, and the Eric Flint's 1632 &")
    w("Beyond issues) as against the nine numbered Gazette anthologies, and the Baen")
    w("eARCs. Second Chance Bird is absent on purpose -- the site says Saving the Dodo")
    w("replaced it, so it is one book under two names and counting both would invent a")
    w("gap. Fire on the Rio Grande and No Ship for Tranquebar appear under the site's")
    w("'No Longer Available' heading AND again as 2026 republications; the later date")
    w("wins, so they are listed as buyable.")

    text = "\n".join(lines)
    print(text)
    if "--md" in argv:
        p = argv[argv.index("--md") + 1]
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print()
        print("written to", p)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
