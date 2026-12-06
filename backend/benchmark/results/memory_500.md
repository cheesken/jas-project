# Memory benchmark (500 + 62 documents)

Run 2026-12-06T01:40:50+00:00. Queries: 14 keyword, 14 phrase, 22 question, 10 temporal, 6 episodic, 8 multihop, 10 unanswerable. 562 chunks; base file times spread over 120 days. Indexing took 7.2 s.

## NDCG@10

| System | original 50 | temporal | episodic | multihop |
| --- | --- | --- | --- | --- |
| bm25 | 0.757 | 0.617 | 0.340 | 0.677 |
| semantic | 0.842 | 0.721 | 0.330 | 0.729 |
| semantic+kg | 0.841 | 0.684 | 0.330 | 0.723 |
| +temporal | 0.839 | 0.900 | 0.818 | 0.723 |
| +multihop | 0.846 | 0.647 | 0.330 | 0.787 |
| full | 0.844 | 0.900 | 0.818 | 0.787 |

## Answer MRR (rank of the document that answers the query)

| System | original 50 | temporal | episodic | multihop |
| --- | --- | --- | --- | --- |
| bm25 | 0.633 | 0.520 | 0.278 | 0.344 |
| semantic | 0.763 | 0.662 | 0.417 | 0.479 |
| semantic+kg | 0.753 | 0.613 | 0.417 | 0.458 |
| +temporal | 0.758 | 0.900 | 0.833 | 0.458 |
| +multihop | 0.750 | 0.562 | 0.417 | 0.604 |
| full | 0.755 | 0.900 | 0.833 | 0.604 |

## Abstention (full system)

At the configured threshold 0.45: said "not in your documents" for 9/10 unanswerable queries and wrongly for 5/74 answerable ones (balanced accuracy 0.916). Time-scoped and entity-matched queries never abstain on similarity alone.

| Threshold | Unanswerable caught | Answerable wrongly refused | Balanced accuracy |
| --- | --- | --- | --- |
| 0.2 | 0/10 | 1/74 | 0.493 |
| 0.25 | 1/10 | 1/74 | 0.543 |
| 0.3 | 2/10 | 1/74 | 0.593 |
| 0.35 | 3/10 | 2/74 | 0.636 |
| 0.4 | 7/10 | 2/74 | 0.836 |
| 0.45 | 9/10 | 5/74 | 0.916 |
| 0.5 | 10/10 | 12/74 | 0.919 |
| 0.55 | 10/10 | 17/74 | 0.885 |
| 0.6 | 10/10 | 21/74 | 0.858 |
| 0.65 | 10/10 | 26/74 | 0.824 |
| 0.7 | 10/10 | 27/74 | 0.818 |

## Answer checking

Support threshold 0.6, sentences checked against the top 5 excerpts.

| Sentences taken from | Should be | Judged supported |
| --- | --- | --- |
| the retrieved answer document | supported | 136/136 |
| another query's answer | unsupported | 1/141 |
| the same topic's related document, not retrieved | unsupported | 4/25 |

## Per query (NDCG@10)

| Query | Kind | bm25 | semantic | semantic+kg | +temporal | +multihop | full |
| --- | --- | --- | --- | --- | --- | --- | --- |
| t01: How much did the mechanic quote last week? | temporal | 0.000 | 0.631 | 0.631 | 1.000 | 0.631 | 1.000 |
| t02: kombucha article I read yesterday | temporal | 0.631 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| t03: Who did I have coffee with this week? | temporal | 0.387 | 1.000 | 0.631 | 1.000 | 0.631 | 1.000 |
| t04: water bill from last month | temporal | 1.000 | 1.000 | 1.000 | 1.000 | 0.631 | 1.000 |
| t05: running club route in July | temporal | 0.631 | 0.631 | 0.631 | 1.000 | 0.631 | 1.000 |
| t06: committee meeting notes this month | temporal | 0.631 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| t07: flights I searched in the past 3 days | temporal | 1.000 | 0.316 | 0.316 | 1.000 | 0.316 | 1.000 |
| t08: packing list from 2 weeks ago | temporal | 0.631 | 0.631 | 0.631 | 1.000 | 0.631 | 1.000 |
| t09: cabin door code in May | temporal | 0.631 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| t10: book club pick this week | temporal | 0.631 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| e01: What was I looking at right before I booked the flight to Denver? | episodic | 0.387 | 0.387 | 0.387 | 1.000 | 0.387 | 1.000 |
| e02: What was I reading after I had the call with the recruiter? | episodic | 0.000 | 0.000 | 0.000 | 1.000 | 0.000 | 1.000 |
| e03: What else was I doing around the time I ordered the birthday cake? | episodic | 0.536 | 0.673 | 0.673 | 0.907 | 0.673 | 0.907 |
| e04: What did I look up while I was planning the Yosemite trip? | episodic | 0.000 | 0.000 | 0.000 | 1.000 | 0.000 | 1.000 |
| e05: Which pages did I visit before I submitted the scholarship application? | episodic | 0.544 | 0.920 | 0.920 | 0.000 | 0.920 | 0.000 |
| e06: What did I watch after I finished the sociology essay? | episodic | 0.571 | 0.000 | 0.000 | 1.000 | 0.000 | 1.000 |
| m01: Which trail did Vikram's sister recommend? | multihop | 0.631 | 0.797 | 0.797 | 0.797 | 0.797 | 0.797 |
| m02: What workshop is Sameer's manager teaching? | multihop | 0.689 | 0.640 | 0.587 | 0.587 | 0.587 | 0.587 |
| m03: What exercises did the therapist Dr. Alvarez referred me to give me? | multihop | 0.797 | 0.797 | 0.797 | 0.797 | 0.797 | 0.797 |
| m04: What is the phone number of Priya's roommate? | multihop | 0.631 | 0.797 | 0.797 | 0.797 | 1.000 | 1.000 |
| m05: Is the keynote speaker's company hiring interns? | multihop | 0.659 | 0.521 | 0.521 | 0.521 | 0.521 | 0.521 |
| m06: What gift should I get my labmate who is getting married? | multihop | 0.631 | 0.689 | 0.689 | 0.689 | 1.000 | 1.000 |
| m07: What is the Venmo of the person who runs Tuesday soccer? | multihop | 0.689 | 0.797 | 0.797 | 0.797 | 0.797 | 0.797 |
| m08: When is my distributed systems TA's lab section? | multihop | 0.689 | 0.797 | 0.797 | 0.797 | 0.797 | 0.797 |
