# Combination into discourse comparison and audit

The division begins with *γ. Redeverbindung.* on printed p. 445. Passage 149 ends on p. 473, the last page of the surviving text in the 1906 edition. The contents begin on p. 474. The [source record](source.json) preserves page and scan coordinates, printed paragraph groups and original callouts. [Print checks](source-checks.json) include the corrections identified after freezing the candidate or audit packet.

## Drafts and synthesis

Each of three independent translators received the complete German division and the whole work as explicitly uncorrected background. Each returned 304 renderings in two consecutive output blocks. The [run record](model-runs.json) identifies the actual models and input hashes. The [prompt recipe](prompt-recipe.json) identifies the exact inputs.

The synthesis uses the Sol candidate as a base. The [changed readings](synthesis-changes.json) give the German, the alternatives and the reasons for departing from the base. The [terminology controls](term-controls.json) and [chosen correspondences](decisions.json) expose consequential choices, including the distinct senses of *Satz* and *Periode* and the conditions for treating word order as grammatical form.

## Audits and revision

Astra and Muse independently compared the same frozen English with the German. Each accounted for all 304 blocks. The [audit record](audits.json) retains all 79 findings and their individual dispositions. The [revision record](revision-changes.json) retains the 73 changed renderings. The translator’s notes identify the two Quechua glosses for the same example, the temporal example called an adverb of place, and the ambiguous pronoun in passage 147.

## Reading and inspection

The [complete reading](reading.md) contains one Arabic sequence of 14 attributed notes and 7 terminology entries. All nine source notes have original anchors. The two 1906 editor notes attached to Humboldt’s citations appear next to those citations in the shared sequence. The [source-unit map](source-unit-map.json) identifies the exact source and English versions.

The edition contains the checked German, three candidates, synthesis and revised English. Use `./humboldt passage 147` to inspect the reading defaults and the earlier pilot versions. The [separate pilot](../difficult-147/revised.md) remains available. English and annotation review is pending. The text follows the provisional 1906 base and awaits manuscript collation and specialist human fidelity review.
