"""
Memory queries that plain semantic search can't answer (see benchmark/memory.py).

Each scenario adds its own timestamped documents to the 500-document corpus:

- temporal:     a time phrase picks between two same-topic documents written at
                different times ("mechanic quote last week" vs the July quote).
- episodic:     the answer is whatever happened near an anchor event ("what was I
                looking at before I booked the flight to Denver?"); the answer
                pages share no words with the question.
- multihop:     the answer document never names the query's subject; a second
                document links them ("Vikram's sister" -> Kavya Menon -> her trail tip).
- unanswerable: nothing in the corpus answers the query; the system should say so.

Documents are (doc, grade): 2 answers the query, 1 is related, 0 is a
deliberate near-miss distractor (kept out of qrels). `at` is the document's
time: file mtime for files, visit time for browser history. Queries are asked
at corpus.BASE_TIME (Wed 2026-09-30 18:00 UTC).

`guards` are words no other document in the corpus may contain, so nothing
outside the labelled documents can be relevant; memory.py checks this.
"""


def note(name, at, text):
    return {"type": "note", "name": name, "at": at, "text": text}


def email(name, at, sender, subject, text):
    return {"type": "email", "name": name, "at": at, "sender": sender, "subject": subject, "text": text}


def pdf(name, at, text):
    return {"type": "pdf", "name": name, "at": at, "text": text}


def visit(at, title, url):
    return {"type": "history", "at": at, "title": title, "url": url}


MEMORY_SCENARIOS = [
    # ------------------------------------------------------------ temporal
    {"id": "t01", "kind": "temporal", "query": "How much did the mechanic quote last week?",
     "guards": ["precision auto", "outback"], "docs": [
         (note("brake_quote", "2026-09-23T17:00", "Precision Auto quoted $640 to replace the front brake pads and rotors on the Outback. They can do it Friday."), 2),
         (note("oil_change_quote", "2026-07-10T11:00", "Precision Auto quote for the Outback: $95 for an oil change and tire rotation, about an hour."), 0)]},
    {"id": "t02", "kind": "temporal", "query": "kombucha article I read yesterday",
     "guards": ["kombucha", "scoby"], "docs": [
         (visit("2026-09-29T21:00", "Second fermentation for kombucha: adding fruit and bottling - Brew Buch", "https://brewbuch.example/second-fermentation"), 2),
         (visit("2026-08-03T20:00", "Kombucha SCOBY hotel: how to store a SCOBY - Brew Buch", "https://brewbuch.example/scoby-hotel"), 0)]},
    {"id": "t03", "kind": "temporal", "query": "Who did I have coffee with this week?",
     "guards": ["verve", "blue bottle", "tomas", "lena"], "docs": [
         (note("coffee_arjun", "2026-09-28T16:00", "Coffee with Tomas Lindgren at Verve on University Ave. He offered to refer me for the data engineering internship at his startup."), 2),
         (note("coffee_lena", "2026-09-02T15:00", "Coffee with Lena Fischer at Blue Bottle. She is moving to Munich in January for a new job."), 0)]},
    {"id": "t04", "kind": "temporal", "query": "water bill from last month",
     "guards": ["san jose water", "ccf"], "docs": [
         (email("water_august", "2026-08-14T09:00", "San Jose Water <billing@sjwater.example>", "Your San Jose Water bill is ready",
                "Your San Jose Water bill for July 10 to August 9: water usage 14 CCF, amount due $86.10 by September 2."), 2),
         (email("water_june", "2026-06-15T09:00", "San Jose Water <billing@sjwater.example>", "Your San Jose Water bill is ready",
                "Your San Jose Water bill for May 10 to June 9: water usage 9 CCF, amount due $61.75 by July 3."), 0)]},
    {"id": "t05", "kind": "temporal", "query": "running club route in July",
     "guards": ["running club", "los gatos creek", "baylands"], "docs": [
         (note("run_club_july", "2026-07-18T08:00", "Running club route for Saturday: Los Gatos Creek Trail out and back from Vasona Park, 6 miles, meet at 7 AM."), 2),
         (note("run_club_sept", "2026-09-12T08:00", "Running club route this Saturday: the Baylands loop, 4 miles at an easy pace, meet at the parking lot at 8 AM."), 0)]},
    {"id": "t06", "kind": "temporal", "query": "committee meeting notes this month",
     "guards": ["okonkwo", "thesis committee"], "docs": [
         (note("committee_sept", "2026-09-16T13:00", "Thesis committee meeting with Dr. Okonkwo: cut the related work section in half and add the latency benchmark to chapter 5."), 2),
         (note("committee_june", "2026-06-03T13:00", "Thesis committee meeting with Dr. Okonkwo: narrow the thesis topic to on-device retrieval and read three papers on dense retrieval."), 0)]},
    {"id": "t07", "kind": "temporal", "query": "flights I searched in the past 3 days",
     "guards": ["kayak", "austin", "portland"], "docs": [
         (visit("2026-09-28T22:00", "Cheap flights from San Jose to Austin | KAYAK", "https://www.kayak.example/flights/SJC-AUS"), 2),
         (visit("2026-08-20T22:00", "Cheap flights from San Jose to Portland | KAYAK", "https://www.kayak.example/flights/SJC-PDX"), 0)]},
    {"id": "t08", "kind": "temporal", "query": "packing list from 2 weeks ago",
     "guards": ["packing list", "poster tube", "sleeping bag"], "docs": [
         (note("packing_sep16", "2026-09-16T19:00", "Packing list for the San Diego conference: laptop charger, poster tube, business cards and a blazer."), 2),
         (note("packing_sep26", "2026-09-26T19:00", "Packing list for the camping weekend: tent, sleeping bag, headlamp and bug spray."), 0)]},
    {"id": "t09", "kind": "temporal", "query": "cabin door code in May",
     "guards": ["cabin", "keypad"], "docs": [
         (note("cabin_tahoe", "2026-05-22T17:00", "Tahoe cabin: the door keypad code is 4417. Checkout is at 11 AM."), 2),
         (note("cabin_mendocino", "2026-02-14T17:00", "Mendocino cabin: the door keypad code is 9083. Firewood is in the shed."), 0)]},
    {"id": "t10", "kind": "temporal", "query": "book club pick this week",
     "guards": ["book club", "zevin", "ishiguro"], "docs": [
         (email("book_club_oct", "2026-09-29T12:00", "Marisol Vega <marisol@example.com>", "Book club: October pick",
                "This month's book club pick is Tomorrow, and Tomorrow, and Tomorrow by Gabrielle Zevin. We meet October 20 at Marisol's place."), 2),
         (email("book_club_sep", "2026-08-25T12:00", "Marisol Vega <marisol@example.com>", "Book club: September pick",
                "September's book club pick is Klara and the Sun by Kazuo Ishiguro. We meet September 22 at the bookstore cafe."), 0)]},

    # ------------------------------------------------------------ episodic
    {"id": "e01", "kind": "episodic", "query": "What was I looking at right before I booked the flight to Denver?",
     "guards": ["denver", "red rocks"], "docs": [
         (email("united_booking", "2026-09-10T14:00", "United Airlines <receipts@united.example>", "Booking confirmation: SJC to Denver",
                "Your United flight from San Jose to Denver on October 15 is confirmed. Confirmation code K7QX2P."), 0),
         (visit("2026-09-10T13:10", "Red Rocks Amphitheatre - Upcoming Concerts", "https://www.redrocksonline.example/concerts"), 2),
         (visit("2026-09-10T13:40", "Denver weather in October - Weather Spark", "https://weatherspark.example/denver-october"), 2)]},
    {"id": "e02", "kind": "episodic", "query": "What was I reading after I had the call with the recruiter?",
     "guards": ["recruiter", "rate limiter", "consistent hashing"], "docs": [
         (note("recruiter_call", "2026-09-15T10:00", "Call with Megan, the Brightwave recruiter: the next round is a system design interview in two weeks."), 0),
         (visit("2026-09-15T10:25", "Designing a rate limiter - System Design Interview", "https://systemdesign.example/rate-limiter"), 2),
         (visit("2026-09-15T10:55", "Consistent hashing explained - ByteByteGo", "https://bytebytego.example/consistent-hashing"), 2)]},
    {"id": "e03", "kind": "episodic", "query": "What else was I doing around the time I ordered the birthday cake?",
     "guards": ["cake", "bloom nation", "sweet lady jane"], "docs": [
         (visit("2026-09-03T19:00", "Order a custom birthday cake - Sweet Lady Jane", "https://www.sweetladyjane.example/custom-cakes"), 1),
         (note("mom_birthday_plan", "2026-09-03T18:30", "Mom's birthday dinner on Saturday: order the cake, pick up flowers, book a table for six."), 2),
         (visit("2026-09-03T19:25", "Same-day flower delivery in Mountain View - Bloom Nation", "https://www.bloomnation.example/mountain-view"), 2)]},
    {"id": "e04", "kind": "episodic", "query": "What did I look up while I was planning the Yosemite trip?",
     "guards": ["yosemite", "half dome", "tioga"], "docs": [
         (note("yosemite_plan", "2026-08-28T21:00", "Yosemite trip plan: October 3 to 5, staying at Curry Village, drive up Friday after class."), 0),
         (visit("2026-08-28T20:35", "Half Dome lottery results - Recreation.gov", "https://www.recreation.example/half-dome-permits"), 2),
         (visit("2026-08-28T21:20", "Tioga Pass road conditions - National Park Service", "https://www.nps.example/tioga-road"), 2)]},
    {"id": "e05", "kind": "episodic", "query": "Which pages did I visit before I submitted the scholarship application?",
     "guards": ["hartwell", "scholarship"], "docs": [
         (email("hartwell_submitted", "2026-09-21T16:00", "Hartwell Foundation <apply@hartwell.example>", "Application received",
                "Thank you, your Hartwell Foundation scholarship application has been submitted. Decisions are sent in December."), 0),
         (visit("2026-09-21T15:05", "Hartwell Foundation scholarship - eligibility and FAQ", "https://hartwell.example/faq"), 2),
         (visit("2026-09-21T15:35", "How to write a scholarship personal statement - Grammarly Blog", "https://www.grammarly.example/blog/scholarship-essay"), 2)]},
    {"id": "e06", "kind": "episodic", "query": "What did I watch after I finished the sociology essay?",
     "guards": ["sociology", "severance", "lofi"], "docs": [
         (note("essay_done", "2026-09-25T23:00", "Finished the final draft of the sociology essay on remote work and submitted it on Canvas."), 0),
         (visit("2026-09-25T23:15", "Lofi hip hop radio - beats to relax to - YouTube", "https://www.youtube.com/watch?v=lofi-radio"), 2),
         (visit("2026-09-25T23:40", "Severance season 2 official trailer - YouTube", "https://www.youtube.com/watch?v=severance-s2"), 2)]},

    # ------------------------------------------------------------ multi-hop
    {"id": "m01", "kind": "multihop", "query": "Which trail did Vikram's sister recommend?",
     "guards": ["vikram", "kavya", "rancho san antonio", "windy hill"], "docs": [
         (note("vikram_family", "2026-09-05T20:00", "Vikram's sister Kavya Menon just moved back to the Bay Area from Seattle."), 1),
         (note("kavya_trail", "2026-09-12T09:00", "Kavya Menon recommended the Rancho San Antonio trail for a sunrise hike. Park at the lower lot."), 2),
         (note("owen_trail", "2026-09-13T09:00", "Owen recommended the Windy Hill trail for a sunset hike. Bring a jacket."), 0)]},
    {"id": "m02", "kind": "multihop", "query": "What workshop is Sameer's manager teaching?",
     "guards": ["sameer", "neha", "kapoor", "pottery", "woodworking"], "docs": [
         (note("sameer_work", "2026-08-30T18:00", "Sameer's manager at the bank is Neha Kapoor."), 1),
         (note("neha_workshop", "2026-09-08T18:00", "Neha Kapoor is teaching a pottery workshop at the community center on Saturday morning."), 2),
         (note("felix_workshop", "2026-09-09T18:00", "Felix is teaching a woodworking workshop at the makerspace on Sunday afternoon."), 0)]},
    {"id": "m03", "kind": "multihop", "query": "What exercises did the therapist Dr. Alvarez referred me to give me?",
     "guards": ["alvarez", "jonah", "reyes", "clamshells", "rehab"], "docs": [
         (note("knee_referral", "2026-08-12T12:00", "Dr. Alvarez referred me to the physical therapist Jonah Reyes for my knee."), 1),
         (note("jonah_exercises", "2026-08-20T12:00", "Jonah Reyes gave me exercises: wall sits for 30 seconds, step-ups and clamshells every day."), 2),
         (note("shoulder_exercises", "2026-08-21T12:00", "Shoulder rehab exercises from the climbing coach: band pull-aparts, wall slides and face pulls three times a week."), 0)]},
    {"id": "m04", "kind": "multihop", "query": "What is the phone number of Priya's roommate?",
     "guards": ["natarajan", "ingrid", "larsen", "sublet"], "docs": [
         (email("sublet_offer", "2026-09-01T10:00", "Priya Natarajan <priya.n@example.com>", "Room for December",
                "Hi! My roommate Ingrid Larsen can sublet your room in December if you still need someone. - Priya Natarajan"), 1),
         (note("ingrid_contact", "2026-09-02T10:00", "Ingrid Larsen's phone number is (650) 555-0142, she prefers texts over calls."), 2),
         (note("hannah_contact", "2026-09-03T10:00", "Hannah's phone number is (408) 555-0177, call her after 6 PM."), 0)]},
    {"id": "m05", "kind": "multihop", "query": "Is the keynote speaker's company hiring interns?",
     "guards": ["keynote", "lumen", "hiroshi", "nimbus"], "docs": [
         (pdf("keynote_notes", "2026-09-18T15:00", "Conference notes. The opening keynote on household robots was given by Hiroshi Sato of Lumen Labs. He showed a robot that folds laundry."), 1),
         (email("lumen_internships", "2026-09-19T09:00", "Lumen Labs Careers <careers@lumenlabs.example>", "Lumen Labs summer internships",
                "Lumen Labs is hiring summer interns for its robotics team. Applications close January 15."), 2),
         (email("nimbus_internships", "2026-09-19T09:30", "Nimbus Robotics Careers <careers@nimbus.example>", "Nimbus Robotics summer internships",
                "Nimbus Robotics is hiring summer interns for its drone team. Applications close February 1."), 0)]},
    {"id": "m06", "kind": "multihop", "query": "What gift should I get my labmate who is getting married?",
     "guards": ["lucia", "moreno", "le creuset"], "docs": [
         (note("lucia_wedding", "2026-09-06T21:00", "Lucia Moreno from my lab is getting married in Napa in November."), 1),
         (note("lucia_gift", "2026-09-14T21:00", "Gift idea for Lucia Moreno: she has been wanting a Le Creuset dutch oven."), 2),
         (note("hannah_gift", "2026-09-15T21:00", "Gift idea for Hannah's birthday: a set of good drawing pencils and a sketchbook."), 0)]},
    {"id": "m07", "kind": "multihop", "query": "What is the Venmo of the person who runs Tuesday soccer?",
     "guards": ["darnell", "venmo", "soccer", "ortega"], "docs": [
         (note("soccer_pickup", "2026-08-25T19:00", "Darnell Price runs the Tuesday night soccer pickup at Ortega Park."), 1),
         (note("darnell_venmo", "2026-09-01T19:00", "Darnell Price's Venmo is @dprice-coach, the league fee is $40."), 2),
         (note("kabir_venmo", "2026-09-02T19:00", "Kabir's Venmo is @kabir-s for the concert tickets."), 0)]},
    {"id": "m08", "kind": "multihop", "query": "When is my distributed systems TA's lab section?",
     "guards": ["wei zhang", "distributed systems", "lab section"], "docs": [
         (note("ds_course", "2026-08-24T10:00", "My TA for distributed systems this semester is Wei Zhang."), 1),
         (note("wei_lab_section", "2026-08-26T10:00", "Wei Zhang runs the lab section on Thursdays from 2 to 4 PM in Engineering 337."), 2),
         (note("stats_lab_section", "2026-08-26T11:00", "Statistics lab section: Mondays 10 to 11 AM in Clark Hall with Professor Lin."), 0)]},

    # ------------------------------------------------------------ unanswerable
    {"id": "u01", "kind": "unanswerable", "query": "What's my locker combination at the gym?", "guards": ["locker"], "docs": []},
    {"id": "u02", "kind": "unanswerable", "query": "When is my niece's graduation?", "guards": ["niece", "graduation"], "docs": []},
    {"id": "u03", "kind": "unanswerable", "query": "What's the gate code for the storage unit?", "guards": ["storage unit", "gate code"], "docs": []},
    {"id": "u04", "kind": "unanswerable", "query": "Which vet did I take the cat to?", "guards": ["vet", "veterinary", "cat"], "docs": []},
    {"id": "u05", "kind": "unanswerable", "query": "What is my blood type?", "guards": ["blood type"], "docs": []},
    {"id": "u06", "kind": "unanswerable", "query": "Which hotel did we stay at in Chicago?", "guards": ["chicago"], "docs": []},
    {"id": "u07", "kind": "unanswerable", "query": "What size is my bike frame?", "guards": ["bike", "bicycle"], "docs": []},
    {"id": "u08", "kind": "unanswerable", "query": "When is the piano recital?", "guards": ["piano", "recital"], "docs": []},
    {"id": "u09", "kind": "unanswerable", "query": "What is my library card number?", "guards": ["library card"], "docs": []},
    {"id": "u10", "kind": "unanswerable", "query": "How much did the new couch cost?", "guards": ["couch", "sofa"], "docs": []},
]
