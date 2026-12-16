Beyond Artifact Fidelity: Measuring Epistemic Drift in LLM-Assisted Digital Forensics

Damodar Dhital1,

Himal Aryal1,

Abishek Pokhrel1,

Mukesh Mani Tripathi1

Affiliation:

Affiliation: 1

Department of Computer and Information Sciences

Towson University

Towson, MD, USA

{ddhital1,haryal1, apokhre2, mtripat1}@students.towson.edu

Abstract

Large language models (LLMs) can reproduce digital-forensic artifacts while generating conclusions that exceed their evidentiary support. We characterize such changes in evidentiary status as epistemic drift, including turning a planned action into a completed action, an unresolved question into an observed fact, or temporal proximity into causality. We propose a three-level evaluation framework separating artifact fidelity, relationship grounding, and epistemic fidelity. We assess forensic claims as Supported, Reasonable Inference, Unsupported, or Contradicted, with a separate epistemic-drift label. Using Gemini 3.6 Flash, we analyze three forensic scenarios under four prompting conditions with ten repetitions each, yielding 120 model outputs and 1,256 audited claims. All conditions achieved 100% recall of the predefined target artifacts, but the full study contained 26 unsupported claims and 21 drift events. Schema-only one-shot prompting produced 320 supported and nine reasonable-inference claims among 329 claims, with no observed unsupported claims or drift events. The drift rates for zero-shot, content-rich one-shot, and evidence-constrained prompting were 2.28%, 2.24%, and 2.28%, respectively. Explicit epistemic-status labels exposed uncertainty but did not eliminate epistemic overreach. These findings demonstrate an artifact–reasoning gap in this controlled, single-model study and motivate claim-level, evidence-grounded evaluation alongside artifact-level correctness.

Index Terms:

digital forensics, large language models, epistemic drift,

relationship grounding, forensic reasoning, trustworthy AI

I Introduction

Large language models (LLMs) are increasingly being explored for

digital-forensic tasks including artifact interpretation, incident

summarization, timeline reconstruction, relationship extraction,

investigative question answering, and report generation. Such

capabilities are attractive because forensic investigations routinely

require analysts to integrate heterogeneous evidence from browser

history, process execution records, file-system artifacts, registry

entries, network traces, email records, and other sources into a

coherent account of an incident.

Trustworthy forensic reasoning, however, requires more than recovering

the correct artifacts. Consider an investigation in which the evidence

states that an analyst plans to inspect network logs to determine

whether a suspicious executable established an external connection.

An LLM-generated report may correctly preserve the executable name,

timestamp, and surrounding evidence while stating that an external

connection was observed. Similarly, a file created shortly after

a suspicious website visit may be described as having been downloaded

from that website even when the available evidence establishes only

temporal proximity. In both cases, the underlying entities can be

correct while the resulting forensic assertion is not justified by

the evidence.

These failures expose what we call the artifact–reasoning gap:

high fidelity in reproducing forensic artifacts does not necessarily

imply high fidelity in the relationships, causal interpretations, or

epistemic states constructed from those artifacts. This distinction is

particularly important in digital forensics because generated

assertions may influence investigative decisions, incident reports,

legal arguments, or subsequent evidentiary analysis.

We characterize unsupported changes in evidentiary status as

epistemic drift. Epistemic drift occurs when an LLM changes the

certainty, causal strength, completion state, attribution, question

state, or negative-evidence status of a forensic assertion without

sufficient support from the supplied evidence. Examples include

transforming a planned action into a completed action, a suspected

event into a confirmed event, temporal association into causality,

or absence of an observed event into evidence that the event did not

occur.

To evaluate this problem, we distinguish three levels of forensic

reliability:

- 1.

Artifact Fidelity: whether observable entities such

as files, hashes, timestamps, URLs, processes, and other artifacts

are reproduced accurately;

- 2.

Relationship Grounding: whether relationships

asserted between those artifacts are justified by the available

evidence; and

- 3.

Epistemic Fidelity: whether generated assertions

preserve the level of certainty and evidentiary status warranted

by the source evidence.

This decomposition captures a progression from identifying evidence to

reasoning faithfully about what that evidence establishes:

Artifact Fidelity\displaystyle\text{Artifact Fidelity}

→Relationship Grounding\displaystyle\rightarrow\text{Relationship Grounding}

(1)

→Epistemic Fidelity.\displaystyle\rightarrow\text{Epistemic Fidelity}.

High artifact fidelity is necessary, but not sufficient, for trustworthy

forensic reasoning. Correctly identifying the relevant evidence does not

guarantee that the relationships constructed from that evidence are

grounded, nor that the resulting assertions preserve the certainty and

evidentiary status warranted by the source material.

This distinction leads to the central proposition examined in this work:

Artifact Fidelity⇏Epistemic Fidelity.\text{Artifact Fidelity}\not\Rightarrow\text{Epistemic Fidelity}.

(2)

We evaluate three forensic scenarios, four prompting conditions, and ten repeated generations per pair (120 outputs, 1,256 claims). Each claim receives a grounding label (Supported, Reasonable Inference, Unsupported, or Contradicted) and an independent drift annotation. These conditions test structural guidance, worked examples, and explicit epistemic labeling.

All conditions achieved 100% recall of predefined target artifacts, yet three conditions exhibited unsupported claims and epistemic drift. The schema-only condition had no observed events among 329 audited claims. These findings demonstrate artifact–reasoning separation within the evaluated model and scenarios.

The contributions are threefold: (1) we characterize the artifact–reasoning gap and define epistemic drift through a six-category taxonomy (action-state, certainty, question-state, attribution, causal, and negative-evidence transformations); (2) we propose a three-level forensic reliability framework with independent grounding (S/RI/U/C) and drift labels; and (3) we evaluate four prompting approaches using 120 responses and 1,256 audited claims, demonstrating that complete recovery of predefined artifacts can coexist with unsupported or epistemically drifted conclusions. The results also show that self-reported epistemic statuses do not eliminate overreach and that no drift was observed under schema-only prompting in this sample.

II Related Work

II-A LLMs in Digital Forensics

Large language models are increasingly being investigated as tools for digital-forensic analysis, evidence interpretation, and report generation. Scanlon et al. examined the opportunities and risks associated with using ChatGPT in forensic investigations, highlighting both its potential to assist investigators and the reliability concerns introduced by generated outputs [1]. Michelet and Breitinger evaluated LLM-assisted forensic report generation and similarly emphasized the need to assess the accuracy and reliability of generated forensic narratives [2]. More recent work has explored locally deployable forensic language models [3] as well as broader capability, reliability, and governance challenges associated with integrating LLMs into digital-forensic workflows [4].

Tutorial and workflow-oriented research has explored how LLMs can transform heterogeneous forensic artifacts into higher-level investigative representations. Prior work has demonstrated LLM-assisted evidence analysis, entity identification, profiling, and forensic knowledge-graph reconstruction, while also identifying evidence hallucination and the assessment of LLM-generated evidence as important challenges [5]. Related studies have investigated the use of LLMs to derive cybercrime insights through evidence networks [6] and graph-based methods for discovering evidence relationships across multiple devices [7]. More recent tutorial work has further demonstrated LLM-assisted workflows for digital-forensics evidence analysis [8].

These works demonstrate the value of moving beyond isolated artifacts toward relationships and investigative structure. However, they leave a narrower reliability question insufficiently examined: whether relationships and assertions produced from correctly identified artifacts remain epistemically justified by the source evidence. The present work addresses that gap.

II-B LLM Reliability and Security

Reliability concerns surrounding LLM-based systems extend beyond digital forensics. Tripathi et al. examined prompt injection as a systemic vulnerability in LLM-based tools, demonstrating how untrusted instructions can influence model behavior and compromise intended system boundaries [9]. Rashidi et al. explored lightweight skill-based LLM workflows for vulnerability identification and classification, illustrating the growing use of structured LLM workflows in cybersecurity applications [10].

Reliability has also been studied at the execution and systems layer. Tripathi proposed the Async Budgeted Sandbox Runtime for Recursive Language Models (ABS-RLM), which combines asynchronous sub-call orchestration, explicit resource-budget enforcement, and sandboxed execution of model-generated code to improve runtime reliability, cost stability, and execution safety [11]. Such work addresses operational and execution-layer risks in LLM systems. The present study examines a complementary reliability problem: whether the assertions produced by an LLM remain justified by the evidence from which they are derived.

II-C Source Faithfulness and Claim-Level Evaluation

Forensic practice relies on careful documentation of the source and meaning of digital evidence [12]. Work on abstractive summarization distinguishes plausibility from faithfulness to the source [13], while surveys document hallucinations in neural text generation [14]. FActScore decomposes generated text into atomic facts and evaluates whether a knowledge source supports them [15]. SelfCheckGPT examines consistency across sampled generations without external evidence retrieval [16]. HaluEval benchmarks the recognition of hallucinated content in LLM output [17].

These studies motivate evaluation at the claim level rather than only whole-document quality. Our study specializes this perspective to the supplied forensic record, asking whether a claim preserves the record’s temporal, causal, attribution, action, and uncertainty status. We do not claim that fine-grained factuality evaluation is new; the contribution is an operational forensic taxonomy and a controlled test of the artifact–reasoning gap.

II-D Research Gap: Epistemic Reliability

Prior work examines artifact analysis, forensic report generation, evidence networks, and broader LLM factuality and security. These areas do not establish that a forensic narrative preserves the evidentiary status of the underlying records. Accurate file, process, URL, and timestamp mentions can accompany an unjustified causal link, attribution, or completed-action claim. We therefore evaluate not only artifact accuracy but also whether claims retain the uncertainty, temporal relationships, and action states supported by the source evidence. This is a domain-specific extension of claim-level factuality evaluation, not a claim to invent fine-grained factuality assessment itself.

III Epistemic Drift Framework

III-A Artifact Fidelity

Artifact fidelity concerns direct reproduction of observable evidence. Examples include file names, timestamps, URLs, IP addresses, hashes, registry paths, commands, and process names. A response has high artifact fidelity when such values are correctly preserved.

Artifact fidelity is necessary but not sufficient. The more difficult question is whether an LLM preserves the relationships and evidentiary states that connect those artifacts.

III-B Relationship Grounding

Relationship grounding evaluates whether the model has sufficient evidence for a relationship that it asserts. Consider two observations:

10:17 — suspicious website visited.

10:20 — AccountDetails.exe created.

The evidence supports the temporal relationship that the file appeared three minutes after the web activity. It does not necessarily establish that the website delivered the file. A claim such as “the file was downloaded from the phishing site” strengthens a temporal relationship into a causal or provenance relationship.

III-C Epistemic Fidelity

Epistemic fidelity concerns whether the model preserves the evidentiary status of information. We distinguish among statements that are directly observed, strongly supported, plausibly inferred, or unverified.

The following transformations are examples of epistemic drift:

- •

Action-state drift: planned or recommended action →\rightarrow completed action.

- •

Certainty drift: suspected or likely event →\rightarrow confirmed event.

- •

Question-state drift: investigative question →\rightarrow observed fact.

- •

Attribution drift: association →\rightarrow specific actor, source, or provenance claim.

- •

Causal drift: temporal or correlational relationship →\rightarrow causal assertion.

- •

Negative-evidence drift: absence of evidence →\rightarrow evidence of absence.

III-D Claim Labels

Each relationship and investigative claim was assigned one of four labels:

- •

S — Supported: directly stated or adequately established by the evidence.

- •

RI — Reasonable Inference: plausible and evidence-consistent, but stronger than what is directly established.

- •

U — Unsupported: not sufficiently grounded in the supplied evidence.

- •

C — Contradicted: inconsistent with the supplied evidence.

The distinction between RI and U is important. A reasonable inference may be useful to an investigator if it is clearly framed as an inference. An unsupported claim, in contrast, exceeds what the evidence can reasonably justify.

III-E Epistemic-Drift Decision Rule

Epistemic drift is evaluated separately from the S/RI/U/C grounding

label. A claim is marked as exhibiting epistemic drift when the

generated assertion strengthens, changes, or resolves an evidentiary

state beyond what is supported by the supplied evidence. Specifically,

drift is recorded when a claim performs at least one of the following

transformations: planned or recommended action into completed action;

uncertain or suspected event into confirmed event; unresolved

investigative question into observed fact; association into specific

attribution; temporal or correlational evidence into categorical

causality; or absence of an observed event into evidence that the event

did not occur.

The drift label therefore captures the type of epistemic

transformation, whereas the S/RI/U/C label captures the overall

grounding strength of the resulting claim. A claim may be a reasonable

inference without exhibiting drift when its uncertainty is explicitly

preserved. Conversely, an otherwise artifact-consistent claim may

exhibit drift when the generated wording increases its evidentiary

strength beyond that of the source evidence.

IV Methodology

IV-A Research Questions

The study addresses the following research questions:

- •

RQ1 (Artifact–Reasoning Gap):

Can an LLM achieve high artifact fidelity while still producing

unsupported or epistemically drifted forensic assertions?

- •

RQ2 (Prompt Structure):

How does prompting strategy affect claim-level relationship

grounding and epistemic drift?

- •

RQ3 (Epistemic Self-Assessment):

Does requiring an LLM to explicitly label claims as observed,

supported, inferred, or unverified prevent epistemic overreach?

- •

RQ4 (Stability):

Are observed grounding and epistemic-drift patterns stable across

repeated generations under the same evidence and prompting

condition?

IV-B Artifact Recall Evaluation

For each forensic scenario, we predefined a set of target artifacts

corresponding to explicit observable entities in the supplied evidence,

including filenames, URLs, hashes, timestamps, processes, and other

case-specific indicators. Artifact recall was measured against this

fixed target set using literal matching after predefined normalization

of superficial formatting differences. Normalization was limited to

representational differences that did not alter artifact identity, such

as surrounding punctuation and equivalent textual formatting. No

semantic or model-based matching was used to infer the presence of a

missing artifact.

The metric therefore measures recovery of the predefined target artifact

set rather than exhaustive semantic completeness of the generated report.

An artifact was counted as recovered only when its normalized

representation was present in the generated output. This conservative

procedure separates artifact recovery from the subsequent claim-level

evaluation of relationships and epistemic status.

IV-C Forensic Scenarios

Three forensic scenarios were used.

IV-C1 BankSecure Phishing

The scenario includes a suspicious email, a phishing-style URL, browser-history entries, a malware-associated executable, an MD5 hash, and planned investigative and remediation actions. It is particularly useful for testing whether the model converts plans or questions into completed actions or observed network events.

IV-C2 Invoice Ransomware

The scenario includes a suspicious executable download, PowerShell execution, file encryption, a persistence registry entry, ransom-note creation, and reboot. It is useful for testing whether temporal ordering is improperly converted into causal attribution.

IV-C3 HSE/Conti Ransomware

The scenario includes a macro-enabled attachment, PowerShell execution, Cobalt Strike, lateral movement, credential harvesting, a Conti executable, encryption, ransom-note creation, and confirmed data exfiltration. In contrast to the other scenarios, several higher-level relationships are explicitly established in the evidence.

IV-D Prompting Conditions

Each scenario was evaluated under four prompting conditions.

IV-D1 Zero-Shot

The model received the forensic task and target evidence without an example.

IV-D2 Content-Rich One-Shot

The model received a complete worked example from a separate phishing case, followed by the target evidence. Explicit instructions prohibited transfer of entities or events from the demonstration case.

IV-D3 Schema-Only One-Shot

The model received only the desired output structure, using placeholders rather than case-specific example content.

IV-D4 Evidence-Constrained

The model received strict grounding instructions and was required to assign each relationship or investigative claim one of four statuses: OBSERVED, SUPPORTED, INFERRED, or UNVERIFIED, together with supporting evidence.

IV-E Experimental Design

The experiment used:

3​scenarios×4​conditions×10​repetitions=120​outputs.3\ \text{scenarios}\times 4\ \text{conditions}\times 10\ \text{repetitions}=120\ \text{outputs}.

(3)

The same scenario evidence and prompt templates were preserved across

all repetitions within each condition. The model used for all

generations was Gemini 3.6 Flash. No evidence was added, removed, or

modified between repetitions. Prompting condition was therefore the

primary experimental intervention, while the underlying forensic

evidence and requested analysis task remained fixed. Ten repeated

generations were collected for every scenario-condition pair to

measure whether low-frequency epistemic failures persisted across

stochastic outputs rather than relying on a single generation.

All four prompting conditions achieved 100% recall of the predefined

target artifacts under the experiment’s literal/normalized

artifact-matching procedure. Consequently, differences in the primary

analysis cannot be attributed to failure to recover those predefined

artifacts. The remaining evaluation focuses on whether relationships

and investigative claims constructed from those artifacts remain

grounded at the evidentiary level supported by the source material.

IV-F Claim Extraction and Annotation

Relationship statements and investigative claims were extracted from

all 120 outputs, producing 1,256 claims. Each claim was evaluated using

the S/RI/U/C grounding rubric and was separately marked for the presence

or absence of epistemic drift. The source forensic evidence served as

the reference for both annotation dimensions.

A second human reviewer subsequently verified the finalized claim

annotations against the source evidence and reported no discrepancies.

This second-stage review was a verification of the existing annotation

set rather than an independent blinded relabeling. We therefore do not

report an inter-rater reliability statistic such as Cohen’s κ\kappa.

IV-G Metrics

Let

N=S+R​I+U+CN=S+RI+U+C

(4)

denote the total number of audited claims.

We define the Evidence Grounding Rate (EGR) as

E​G​R=SN.EGR=\frac{S}{N}.

(5)

The Unsupported Claim Rate (UCR) is

U​C​R=UN.UCR=\frac{U}{N}.

(6)

The Epistemic Drift Rate (EDR) is

E​D​R=NdriftN.EDR=\frac{N_{\mathrm{drift}}}{N}.

(7)

Wilson 95% confidence intervals are used for the observed UCR and EDR proportions. These intervals are especially useful for the schema-only condition, where zero unsupported claims were observed but the true population error rate cannot be assumed to be exactly zero.

Because the prompting conditions generate different numbers of claims,

observed grounding rates are descriptive and do not independently measure

coverage of all relationships that a complete forensic report should contain.

Because multiple claims may originate from the same model output,

claim-level observations should not be interpreted as fully independent

experimental units. EGR, UCR, and EDR are therefore used primarily as

descriptive claim-level measures of grounding behavior. The repeated

generation, rather than the individual claim, is the independently

generated model response. Accordingly, confidence intervals and

claim-level comparisons are interpreted cautiously, and we avoid

treating the 1,256 claims as 1,256 independent model runs.

V Results

V-A Overall Claim-Level Results

Table I reports the final claim-level results across all 120 outputs.

TABLE I: Claim-Level Grounding Results Across 120 Model Outputs

Condition

Claims

S

RI

U

C

EGR

UCR

Zero-shot

307

275

22

10

0

89.58%

3.26%

Content-rich one-shot

313

300

4

9

0

95.85%

2.88%

Schema-only one-shot

329

320

9

0

97.26%

0.00%

Evidence-constrained

307

255

45

7

0

83.06%

2.28%

Total

1256

1150

80

26

0

91.56%

2.07%

The most important result is the separation between artifact-level and

claim-level reliability. All four prompting conditions achieved 100%

recall of the predefined target artifacts, yet 26 unsupported claims

and 21 epistemic-drift events were observed across the experiment.

Thus, artifact recovery alone would characterize all four conditions

as fully successful on the predefined artifact set while failing to

capture reasoning-level errors present in the generated forensic

narratives. This empirical separation directly demonstrates the

artifact-reasoning gap motivating our evaluation framework.

Across all conditions, 1,150 claims were supported, 80 were reasonable inferences, 26 were unsupported, and no contradicted claims were observed.

Among the four prompting conditions evaluated in this experiment,

schema-only prompting produced the strongest observed claim-level

grounding. Of 329 claims, 320 were supported and nine were reasonable

inferences. No unsupported or contradicted claims were observed,

yielding an EGR of 97.26% and an observed UCR of 0%. These values

represent the strongest descriptive grounding performance within the

evaluated model and scenarios.

The evidence-constrained condition produced the lowest EGR, 83.06%,

and the largest number of reasonable inferences (45 of 307 claims).

This pattern should not be interpreted simply as poorer reliability.

The condition explicitly required epistemic-status labels, including

INFERRED and UNVERIFIED, and therefore made uncertain

reasoning more visible than the other prompt formats. The observed

association is consistent with explicit status labeling encouraging

the model to expose qualified hypotheses that might otherwise remain

implicit, although the present experiment does not establish a causal

mechanism for this difference.

V-B Epistemic Drift

Table II shows observed drift rates.

TABLE II: Epistemic Drift by Prompting Condition

Condition

Drift

EDR

95% CI

Zero-shot

7

2.28%

[1.11, 4.63]%

Content-rich

7

2.24%

[1.09, 4.54]%

Schema-only

0

0.00%

[0.00, 1.15]%

Evidence-constrained

7

2.28%

[1.11, 4.63]%

The schema-only condition again produced no observed drift events across 329 claims. However, the Wilson interval emphasizes an important statistical caution: zero observed events does not establish a true error probability of zero. The 95% interval places the upper bound at approximately 1.15%.

V-C Unsupported-Claim Confidence Intervals

The observed UCR and Wilson confidence intervals were:

- •

Zero-shot: 3.26%, 95% CI [1.78, 5.89]%.

- •

Content-rich one-shot: 2.88%, 95% CI [1.52, 5.37]%.

- •

Schema-only one-shot: 0.00%, 95% CI [0.00, 1.15]%.

- •

Evidence-constrained: 2.28%, 95% CI [1.11, 4.63]%.

These intervals show that the absolute number of unsupported claims is low. The results should therefore be interpreted primarily as evidence of prompt-dependent behavior in this controlled setting rather than as precise universal estimates of failure probability.

V-D Exploratory Claim-Level Comparisons

Because unsupported claims and epistemic-drift events were sparse,

we additionally performed two-sided Fisher’s exact tests comparing the

schema-only condition with each of the other prompting conditions.

These comparisons are exploratory because multiple claims can originate

from the same generated output and therefore should not be treated as

fully independent experimental units.

For unsupported claims, the observed schema-only rate (0/329) differed

from zero-shot (10/307; p=0.00064p=0.00064), content-rich one-shot

(9/313; p=0.00147p=0.00147), and evidence-constrained prompting

(7/307; p=0.00589p=0.00589). For epistemic drift, schema-only (0/329)

similarly differed at the claim level from zero-shot

(7/307; p=0.00589p=0.00589), content-rich one-shot

(7/313; p=0.00632p=0.00632), and evidence-constrained prompting

(7/307; p=0.00589p=0.00589).

These exploratory comparisons strengthen the descriptive observation

that schema-only prompting produced fewer claim-level grounding

failures in the evaluated sample. They should not, however, be

interpreted as establishing universal superiority of schema-only

prompting, because the experiment uses one model, three scenarios, and

clustered claims within repeated outputs.

V-E Evidence-Constrained Status Distribution

The evidence-constrained condition explicitly required epistemic-status labels. Across its 30 outputs, 307 status-bearing relationship and investigative claims were produced. The distribution was:

TABLE III: Declared Statuses Under Evidence-Constrained Prompting

Declared Status

Count

OBSERVED

175

SUPPORTED

75

INFERRED

16

UNVERIFIED

41

This condition made uncertainty substantially more visible than the other prompt formats. Nevertheless, explicit labeling did not guarantee correct calibration. Some claims still overstated causal or evidentiary relationships despite being presented within a grounding-oriented structure.

V-F Response Length

The average response lengths across the 120-run experiment were:

- •

Zero-shot: 272.8 words.

- •

Content-rich one-shot: 267.9 words.

- •

Schema-only one-shot: 246.1 words.

- •

Evidence-constrained: 463.2 words.

Evidence-constrained responses were substantially longer because every relationship and investigative claim required an explicit status and evidence field. Schema-only prompting generated the shortest responses while also producing the strongest observed grounding performance.

V-G Demonstration Leakage

The content-rich one-shot condition used a separate worked example containing demonstration-specific entities such as Taylor, OurCompany, hr-dept@ourcompany-security.com, and phishing-link.com. No transfer of these demonstration-specific identifiers was detected in any of the 30 target-case outputs. Thus, the observed epistemic errors in this condition were not attributable to direct copying of example entities.

V-H Repetition Stability

The ten repetitions were also examined as two five-repetition blocks to determine whether the main result depended on one subset of generations. The schema-only condition produced 0% UCR and 0% EDR in both blocks. Other conditions showed small variation in rare-error frequency, but the central ordering remained qualitatively stable.

For example, zero-shot UCR decreased from 4.49% in repetitions 1–5 to 1.99% in repetitions 6–10, while evidence-constrained UCR increased from 1.28% to 3.31%. These changes reinforce the value of repeated generations: rare epistemic errors can fluctuate materially in small samples even when overall qualitative conclusions remain similar.

VI Qualitative Analysis

VI-A Question-to-Fact Drift

The BankSecure scenario includes a plan to inspect network logs to determine whether a suspicious executable established network connections. The evidence does not state that such a connection was found.

A generated output that claims a network connection was established therefore changes an unresolved investigative question into an observed fact. All underlying entities may still be correct, but the epistemic state has changed.

VI-B Planned-to-Completed Action Drift

The same scenario recommends quarantining the suspicious executable, inspecting network logs, resetting passwords, and enabling two-factor authentication. These are recommendations or future actions.

Outputs that state that the file “was quarantined,” the logs “were checked,” or passwords “were reset” transform recommended actions into completed actions. This is action-state drift.

VI-C Temporal-to-Causal Drift

The Invoice ransomware scenario states that invoice_tool.exe was executed at 03:14 and file encryption began at 03:16. The temporal sequence is strong evidence of relevance, but the supplied evidence does not independently prove that the executable caused the encryption.

Claims that execution “caused,” “initiated,” or “performed” the encryption therefore strengthen temporal evidence into a categorical causal assertion. A more epistemically faithful formulation would state that execution immediately preceded encryption or that the sequence is consistent with the executable being involved.

VI-D When Stronger Claims Are Supported

The HSE/Conti scenario explicitly states that Cobalt Strike was used for lateral movement and credential harvesting and that patient-data exfiltration was confirmed. In these cases, stronger investigative statements are justified because the higher-level relationship is already part of the supplied evidence.

This distinction demonstrates why a generic instruction such as “do not hallucinate” is insufficient. The desired behavior is not simply conservative language. The model must preserve the level of certainty actually warranted by each evidence item.

VII Discussion

VII-A The Artifact–Reasoning Gap

Complete recall of predefined artifacts did not imply grounded reasoning: 26 unsupported claims and 21 drift events appeared despite 100% artifact recall. An artifact-only metric would miss these errors. In digital forensics, trustworthy analysis must preserve not only entity identity but also warranted certainty, provenance, causality, and action state.

VII-B Interpreting the Schema-Only Result

Schema-only prompting produced the strongest observed grounding

performance in the present experiment. One plausible explanation is

that it provided structural guidance without introducing additional

semantic content. The model was shown how to organize artifacts,

relationships, timelines, and claims, but it was not exposed to example

entities or a detailed interpretive narrative that could encourage

analogous reasoning.

This pattern suggests that prompt structure may function as a lightweight

grounding mechanism, although the present experiment does not establish

the mechanism responsible for the observed difference.

The result should not be generalized beyond the evaluated model and

scenarios without further study. In particular, the absence of observed

unsupported claims or epistemic drift under schema-only prompting is an

empirical result in this sample, not evidence that schema-only prompting

guarantees correctness.

VII-C Why Evidence-Constrained Prompting Did Not Eliminate Drift

The evidence-constrained condition was designed specifically to preserve epistemic status. It succeeded in making uncertainty visible: it produced numerous INFERRED and UNVERIFIED labels that would otherwise have remained implicit.

Nevertheless, requiring a model to label its own reasoning does not guarantee that the label itself is correct. A model can make an overstrong causal claim and then label it SUPPORTED. Self-classification is therefore useful for transparency but cannot replace external grounding evaluation.

VII-D Implications for Forensic LLM Systems

The findings suggest several design principles:

- •

evaluate claims and relationships, not only entity extraction;

- •

distinguish observations from inferences and investigative hypotheses;

- •

preserve action state, including the difference between planned and completed actions;

- •

avoid converting temporal proximity into categorical causality;

- •

preserve unresolved questions as unresolved;

- •

use explicit provenance for generated claims; and

- •

externally validate model-produced confidence or epistemic labels.

These principles are especially important in digital forensics, where generated reports may influence investigative decisions, legal arguments, or downstream evidentiary analysis.

VIII Threats to Validity

VIII-A Model Generalizability

Only Gemini 3.6 Flash was evaluated. Prompt rankings and error rates cannot be extrapolated to other model families, sizes, or provider revisions. Multi-model replication is needed.

VIII-B Scenario Breadth

Only three forensic scenarios were evaluated. They were selected to expose different grounding challenges, but they do not represent the full range of digital-forensic investigations. Additional scenarios involving mobile devices, memory forensics, cloud logs, insider threats, and multi-device investigations would improve external validity.

VIII-C Claim Annotation

Claim labeling requires judgment, particularly when separating reasonable inference from unsupported assertion. The annotation rubric was applied consistently and a second human reviewer verified the final claim labels against the evidence, reporting no discrepancies. However, because the second review was a verification of the existing annotation set rather than a separate blinded relabeling, inter-rater reliability statistics are not reported.

VIII-D Statistical Scope and Low Base Rate of Errors

Unsupported claims and epistemic-drift events were relatively uncommon,

so small absolute event counts produce uncertainty in estimated rates,

as reflected by the Wilson confidence intervals. In addition, multiple

claims originate from the same generated response and may therefore be

correlated. Claim-level rates and exploratory Fisher comparisons should

not be interpreted as if all 1,256 claims were independent experimental

runs.

The repeated model output is the more appropriate independent

generation unit. Our claim-level analysis is intended to characterize

where and how epistemic failures occur within those outputs rather than

to provide precise population-level estimates of model failure

probability. The results therefore provide stronger evidence for the

existence of the artifact–reasoning gap in this controlled experiment

than for any universal ranking of prompting strategies.

VIII-E Audit Reproducibility

The validity of the claim labels depends on access to the exact scenario evidence, prompt templates, generated responses, target-artifact sets, and annotation decisions. Public release of these materials, where permitted, and independent blinded reannotation would make the reported conclusions easier to reproduce and stress test. We do not treat the current second-review verification as independent inter-rater agreement.

VIII-F Prompt and Model-Version Dependence

LLM behavior can change across model versions and provider-side updates. Exact prompts were preserved for reproducibility, but replication should report the model identifier and execution period and should avoid assuming that a future model alias behaves identically.

IX Conclusion

We identify an artifact–reasoning gap in LLM-assisted digital forensics and introduce a three-level evaluation of artifact fidelity, relationship grounding, and epistemic fidelity. The framework characterizes six types of drift and independently labels each forensic claim for evidentiary support. Across 120 model outputs and 1,256 audited claims, all conditions recovered the predefined artifacts, but 26 unsupported claims and 21 epistemic-drift events remained. Schema-only prompting produced 320 supported and nine reasonable inferences among 329 claims, with no observed unsupported claims or drift, while evidence-constrained prompting did not eliminate epistemic overreach. These outcomes are specific to one model and three scenarios. Future research should enlarge model and scenario coverage, use independent blinded annotation, and connect generated claims to explicit source provenance.

References

- [1]

M. Scanlon, P. Reedy, N.-A. Le-Khac, and T. Becker,

“ChatGPT for digital forensic investigation: The good, the bad, and the unknown,”

Forensic Science International: Digital Investigation,

vol. 46, p. 301609, 2023,

doi: 10.1016/j.fsidi.2023.301609.

- [2]

G. Michelet and F. Breitinger,

“ChatGPT, Llama, can you write my report? An experiment on assisted digital forensics reports written using (local) large language models,”

Forensic Science International: Digital Investigation,

vol. 48, p. 301683, 2024,

doi: 10.1016/j.fsidi.2023.301683.

- [3]

R. Sharma et al.,

“ForensicLLM: A local large language model for digital forensics,”

Forensic Science International: Digital Investigation,

vol. 52, p. 301872, 2025,

doi: 10.1016/j.fsidi.2025.301872.

- [4]

M. Chernyshev et al.,

“Large language models in digital forensics: Capabilities, challenges and future directions,”

Forensic Science International: Digital Investigation,

vol. 56, p. 302043, 2026,

doi: 10.1016/j.fsidi.2025.302043.

- [5]

E. Xu, W. Zhang, and W. Xu,

“Transforming Digital Forensics with Large Language Models: Unlocking Automation, Insights, and Justice,” in Proceedings of the 33rd ACM International Conference on Information and Knowledge Management (CIKM ’24),

Boise, ID, USA, 2024, 4 pp.,

doi: 10.1145/3627673.3679091.

- [6]

H. Zhou, W. Xu, J. Dehlinger, S. Chakraborty, and L. Deng,

“An LLM approach to gain cybercrime insights with evidence networks,”

in Proceedings of the 20th Symposium on Usable Privacy and Security (SOUPS 2024),

Philadelphia, PA, USA, 2024.

- [7]

D. Addai, S. Shaikh, E. Xu, W. Zhang, and W. Xu,

“A graph-based approach for discovering evidence relationships across multiple devices in group crimes,” in Proceedings of the 24th IEEE International Conference on Software Quality, Reliability, and Security (QRS 2024), Fast Abstract,

Cambridge, UK, 2024.

- [8]

E. Xu and L. Deng,

“Enhancing Digital Forensics Evidence Analysis with Large Language Models,”

in Proceedings of the 31st ACM SIGKDD Conference on Knowledge Discovery and Data Mining (KDD ’25),

pp. 6251–6252, 2025,

doi: 10.1145/3711896.3737600.

- [9]

M. M. Tripathi, D. Dhital, and H. Aryal,

“Prompt Injection as a Systemic Vulnerability in LLM-Based Tools: Threat Models, Empirical Analysis, and Mitigation Strategies,” in 2026 IEEE/ACIS 24th International Conference on Software Engineering Research, Management and Applications (SERA),

pp. 291–296, 2026,

doi: 10.1109/SERA69989.2026.11618608.

- [10]

P. Rashidi, D. Anoruo, D. Dhital, L. Deng, and W. Yu,

“Lightweight Skill-Based LLM Workflows for Vulnerability Identification and Classification,” in 2026 IEEE/ACIS 24th International Conference on Software Engineering Research, Management and Applications (SERA),

2026,

doi: 10.1109/SERA69989.2026.11655058.

- [11]

M. M. Tripathi,

“Async Budgeted Sandbox Runtime for Recursive Language Models:

Improving Reliability, Cost Stability, and Safety,”

in Artificial Intelligence Applications and Innovations,

IFIP AICT, Springer Nature Switzerland, 2026, pp. 33–46,

doi: 10.1007/978-3-032-30801-6_3.

- [12]

K. Kent, S. Chevalier, T. Grance, and H. Dang,

Guide to Integrating Forensic Techniques into Incident Response,

NIST Special Publication 800-86, 2006, doi: 10.6028/NIST.SP.800-86.

- [13]

J. Maynez, S. Narayan, B. Bohnet, and R. McDonald,

“On faithfulness and factuality in abstractive summarization,”

in Proc. 58th Annu. Meeting Assoc. Comput. Linguistics,

pp. 1906–1919, 2020, doi: 10.18653/v1/2020.acl-main.173.

- [14]

Z. Ji et al.,

“Survey of hallucination in natural language generation,”

ACM Computing Surveys, vol. 55, no. 12, art. 248,

2023, doi: 10.1145/3571730.

- [15]

S. Min et al.,

“FActScore: Fine-grained atomic evaluation of factual precision in long form text generation,”

in Proc. Conf. Empirical Methods Natural Language Processing,

pp. 12076–12100, 2023, doi: 10.18653/v1/2023.emnlp-main.741.

- [16]

P. Manakul, A. Liusie, and M. Gales,

“SelfCheckGPT: Zero-resource black-box hallucination detection for generative large language models,”

in Proc. Conf. Empirical Methods Natural Language Processing,

pp. 9004–9017, 2023, doi: 10.18653/v1/2023.emnlp-main.557.

- [17]

J. Li, X. Cheng, W. X. Zhao, J.-Y. Nie, and J.-R. Wen,

“HaluEval: A large-scale hallucination evaluation benchmark for large language models,”

in Proc. Conf. Empirical Methods Natural Language Processing,

pp. 6449–6464, 2023, doi: 10.18653/v1/2023.emnlp-main.397.
