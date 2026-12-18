"""Labels: how well the factory's automated later-state signals find the overlord's errors (plan Phase 7), and how often
a human acted on the factory (plan Phase 8).

`labels.recall` is the recall table (offline, from one weekly snapshot); `labels.owed` is the stranded-owed check
(live coord reads of the owed items the overlord left); `labels.touch` is the operator-touch series (live coord reads of
the served operator-input summary, bound to one weekly snapshot's manifest, with the prompt-document heads, their tier
fields and GitHub events as cross-checks), never a denominator."""
