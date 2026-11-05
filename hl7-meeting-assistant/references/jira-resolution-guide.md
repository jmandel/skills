# HL7 Jira resolution guide

Use when explaining resolution choices, preparing a disposition, or carrying out a chair-directed Jira update. For the existing vote-only helper, use [jira.md](jira.md).

Sources: HL7's [Specification Feedback](https://confluence.hl7.org/pages/viewpage.action?pageId=19136736) and [Managing Specification Feedback](https://confluence.hl7.org/pages/viewpage.action?pageId=40738654), cross-checked with the current FHIR project's transition metadata and resolution-screen field help on 2026-11-04. This describes Specification Feedback projects, not every HL7 Jira project. Recheck available actions and validators on the actual issue.

## State, proposal, and formal decision

`Submitted → Triage → Triaged` establishes that an issue is categorized and ready for work-group consideration; a responsible Work Group is required for triage. Assignment for missing information moves an open issue to **Waiting for Input**. Providing that input returns it to Submitted or Triaged according to whether a Work Group is set.

**Propose Disposition** saves proposed resolution fields while the issue remains **Triaged**. There is no separate “Proposed” status in the current FHIR workflow. A populated Resolution field is therefore not proof of an adopted decision. The appropriate resolution transition makes the decision official. HL7 documentation also calls this action “Propose Resolution.”

For an approved change, the usual progression is **Resolved - change required → Change Applied → Applied → Published**. Applied means the source has been changed; Published means an official release includes it. **Deferred** means reconsider in a future release. Resolution describes the decision; status describes its workflow stage. See the [base state and resolution definitions](https://confluence.hl7.org/pages/viewpage.action?pageId=19136736).

## Choose the disposition and action

| Resolution | Meaning and required explanation | Usual action / result |
| --- | --- | --- |
| Persuasive | Accept the requested change. Add precise implementation wording when the request itself is vague. | Change Request: **Will Update Spec** → change required. Technical Correction: **Will Fix**. |
| Persuasive with Modification | Accept the concern or intent, but adjust the proposed remedy. State exactly what will change. | **Will Update Spec** → change required. |
| Not Persuasive with Modification | Reject the proposed change or premise, but commit to a different change. Explain both the rejection and the change. | **Will Update Spec** → change required. |
| Not Persuasive | Make no change because of this issue. Explain why. Agreement with the general concern is insufficient to choose Persuasive if this issue causes no change. | **Reject Request** (or **Reject Fix**, where available) → no change. |
| Considered for Future Use | Defer consideration beyond the current release; explain the intended follow-up. | **Defer Request/Fix**, where available → Deferred. |
| Considered - Question answered | Answer a Question in Resolution Description; no specification change. | **Answer Question** → no change. |
| Considered - No action required | Acknowledge a Comment; no specification change. Description is optional. | **Acknowledge Comment** → no change. |
| Duplicate | The issue adds no distinct concern; resolution follows the surviving issue. Identify the target. | **Duplicate** for an open target; **Duplicate with Vote** / documented “Voted Duplicate” for a resolved target. |
| Retracted | The submitter withdraws their own unresolved issue where permitted. | Submitter's close/withdraw action → no change. Do not impersonate the submitter. |

These meanings and issue-type restrictions come from [HL7's resolution guidance](https://confluence.hl7.org/pages/viewpage.action?pageId=40738654). A Change Request normally requires a work-group vote. Questions and Comments do not produce specification changes; a Technical Correction is an obvious, noncontroversial fix that does not change conformant application behavior. If the needed change exceeds that scope, use the appropriate Change Request process. Ballot-linked issues need particular care before changing their type or scope.

Generic Jira options such as Done or Won't Do can appear in an unfiltered proposal dropdown; their presence does not make them suitable HL7 dispositions. **Not Related** concerns an individual ballot vote's relationship to the ballot, not the disposition of the feedback issue itself.

## Category and impact are separate decisions

The following definitions paraphrase the **Change Category** and **Change Impact** help on [HL7 Jira](https://jira.hl7.org/)'s resolution screens (Workflow → Propose Disposition). Classify the actual proposed change, not the number of words edited or the issue's title.

| Change Category | Select when |
| --- | --- |
| Clarification | Improve understanding without changing functionality. |
| Correction | Repair a specification defect that prevents it working as designed. |
| Enhancement | Add capability to the specification. |

| Change Impact | Select when |
| --- | --- |
| Non-substantive | Code changes should not be necessary; clarified interpretation can nevertheless lead an implementer to change code. |
| Compatible, substantive | Existing data remains valid, although supporting new data may require code changes. Compatible does not mean non-substantive. |
| Non-compatible | Existing data may become invalid under the revised specification, requiring code changes and conversion work. |

Choose both axes independently and explain the compatibility consequence when recommending a value. A Correction can be substantive or breaking. A small wording change can alter obligations. For behavior-only changes where the data-oriented field help does not settle the classification, identify that uncertainty and consult the applicable HL7/product rules rather than guessing.

**Technical Correction** is an issue type with non-substantive impact, not the current Change Category option. An older management-guide table labels the category “Technical Correction”; the live category choices are Clarification, Correction, and Enhancement. Apply the definition and the current screen, while preserving existing values in vote-only work.

## Populate the resolution screen

| Field | What to enter |
| --- | --- |
| Resolution Description | An actionable change instruction, rejection rationale, or answer—not a transcript. For either “with Modification” choice, specify the actual change; for Not Persuasive with Modification, also explain the rejected part. HL7 requires descriptions except for Persuasive, Considered for Future Use, Considered - No action required, Duplicate, and Retracted. |
| Resolution Vote / Vote Date | Recorded mover and seconder with first and last names, then `Mover / Seconder : for-against-abstain`; use the meeting's date. HL7 guidance checks affirmatives exceed negatives and exceed one; also respect the group's decision-making practices. Do not invent a successful vote or infer counts from attendance. |
| Work Group | The group responsible for resolution. Preserve the assignment unless reassignment is requested and justified. |
| Assignee | For an open issue, the person expected to supply missing input; after approval, the person implementing the change. Do not assign the chair merely because they chaired the vote. |
| Pre Applied | Yes only when the proposed source change already exists before approval. It is not a synonym for proposed, approved, or planned. |
| Applied for Version | The intended or actual release receiving the change; HL7 guidance assumes the next release unless specified otherwise. Use an available version and do not invent one. |
| Grouping / Scheduling / Priority | Grouping supports persistent categorization and block votes; Scheduling identifies planned discussion and is cleared on resolution. Set Priority only within the requested triage/planning scope. |
| Request in-person | People who asked to participate in significant discussion; preserve requests unless their removal is authorized by the requester. |
| Specification, Summary, Description, location/artifact/page fields | Preserve the submitted issue's scope. Required existing fields may need carrying through a workflow screen; that is not permission to rewrite the request. |

Use the [management guide](https://confluence.hl7.org/pages/viewpage.action?pageId=40738654) together with the actual screen. REST `required: false` is not proof a field is optional under all conditional validators or HL7 process rules. Conversely, do not fabricate metadata merely to fill every visible field. Some actions set the resolution automatically and omit its selector.

## Chair-directed drafting and voice commands

Distinguish **suggesting a disposition**, **saving a proposed disposition in Jira**, and **recording an adopted resolution**. A request to help populate or propose dispositions authorizes that work within its stated scope; it is different from a vote-only task, which preserves the existing proposal.

When the user delegates chair-directed voice control, establish the chair/source mapping once from session context. On a personal workstation, the microphone commonly carries the local user's speech, but the channel alone does not identify the chair. Direct commands from the designated speaker can authorize in-scope edits without an additional typed confirmation. Discussion, quoted suggestions, and other participants' speech are not automatically commands. Clarify only if the speaker authority, target issue, or intended change is materially ambiguous.

For an instruction to save a proposal:

1. Read the exact issue, current fields, and available transitions. Summarize the intended disposition, wording, and classification; distinguish any assistant recommendation from a chair-specified choice.
2. Use **Propose Disposition** to save the authorized fields. Preserve unrelated fields and carry required existing values unchanged. Check for concurrent edits immediately before submission. A required Resolution selector or its default value does not establish consensus; choose only a proposal supported by the instruction or delegated judgment.
3. Read back the changed fields and status. Report the saved proposal briefly; it remains a proposal until the resolution transition. For a draft-only request, return proposed text without writing Jira.

A clear delegation does not require approval of every keystroke. If the chair asks the assistant to choose metadata, apply the definitions above, explain consequential choices, and ask only where the facts do not determine an appropriate value. Formal adoption still needs the designated written vote record where a vote is required; a voice instruction to draft does not supply that vote.

The bundled `jira_votes.py` is deliberately vote-only: it cannot draft or reclassify proposals. Use the authenticated Jira workflow form or a separately guarded transition request for proposal editing; do not weaken its protected-field checks to accomplish a different task.

## Special workflow cases

- **Pre-applied changes:** use **Approve Pre-applied Request/Fix** only if the adopted change matches what is already applied. This can go directly to Applied. Otherwise record the actual required change; do not claim implementation is complete.
- **Duplicates and related issues:** use HL7's dedicated transitions, including **Adjust Relations** for related links. Duplicate targets must meet the same-project/specification and ballot constraints. Do not manually manipulate links to bypass them.
- **Block votes:** **Apply block vote** can propagate a recorded vote to eligible Triaged Change Requests in the same specification with the same `Block-Vote...` Grouping and prepared dispositions. Use only for an explicitly authorized, verified issue set—not every similarly labeled issue by assumption.
- **Re-open:** generally needs a vote and an explanatory comment; locked-ballot withdrawals can prohibit it. It archives and clears the prior disposition and can reinstate withdrawn negatives. Do not use it as a casual field-edit workaround.
- **Applied / Published:** Change Applied records implementation, ideally with a commit reference. Publication is an administrator's release action. A meeting vote alone establishes neither.

These cases are described in [Managing Specification Feedback](https://confluence.hl7.org/pages/viewpage.action?pageId=40738654). Available actions vary with issue type, existing proposal, pre-applied state, permissions, and ballot links. Discover transition IDs at runtime; do not force a remembered ID when the action is absent. The vote helper is not a general implementation of all these workflows.
