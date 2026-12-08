---
name: release-review
description: Review a release or publication when the project or the user calls for a full review.
---

# Review before publication

Use this process when a project or the user requests a full release or publication review. Follow the project’s policy for routine contributions. Reuse an existing review when it covers the exact material and what the next action will expose.

## Set up the review

- Identify the exact material the audience will receive. Record the commit and the release range, or save the final text or artifact and record its digest. Include attachments, generated output, and metadata that will ship with it. For a first publication or visibility change, include existing material and history the action will expose.
- Follow the project’s requirements for the review environment, reviewers and models. Give reviewers the target, audience and acceptance checks. Keep drafts and findings private. If a required reviewer cannot run, report that blocker and get approval for a substitution.

## Run the review

- **Security.** Review trust boundaries, permissions, dependencies, and unsafe defaults that apply to the material.
- **Functionality.** Verify documented behavior and published claims. Run the relevant tests and record the results.
- **Bugs.** Check edge cases and failure paths. For written content, check factual errors, broken links, and steps a reader cannot reproduce.
- **Architecture.** Check whether the implementation supports its stated guarantees. For content about a system, check how the content describes its design and boundaries.
- **Accidental disclosure.** Inspect the material, attachments, and metadata that will become visible. Check any repository history, logs, or artifacts that publication exposes. Look for secrets, personal details, internal names, and private URLs. Record findings with locations and redact sensitive values. Keep those values out of review packets, reports, and public comments.

Review the whole release or publication and give each of the five areas a result. Explain any area or check that cannot apply. Keep unverified checks distinct from passing checks.

Prepare a private Markdown review packet with the pinned target and range or digest, review material, redacted findings, and acceptance evidence. Include the final text or provide the pinned files in a checkout safe for both reviewers to read. A packet inside a Git checkout gives reviewers access to its committed snapshot. Use a packet outside the checkout if the snapshot contains unrelated sensitive material, and include only the cleared material they need. Check that both reviewers can examine everything the gate covers.

Follow the **cross-review** skill's backend selection and two-pass limit. Run `xreview plan <packet> --author-family <family>` using the author’s model family for both code and text publications. The private packet runs both reviewers and keeps this review independent of the usual branch or PR cycle. Keep the results private.

For the follow-up, include the actual source diff and any changed publication text in the packet. Reviewers receive the changes to the packet, so updating a commit ID alone leaves the source changes out of the follow-up.

Use the models and effort specified by the project or user. If a model is pinned, verify the model and effort in the receipt. Get permission before posting review material publicly.

## Record the verdict

Give the user the reviewed target, findings with severity and location, checks run, gaps, both reviewer results, and a verdict. A clean verdict requires review coverage for the final material and resolution of blocking findings. If the material changes, verify that the final version is covered before publishing. Report blockers and wait for the user's decision when a required check remains unavailable. A review verdict leaves publication authorization and merging with the user.
