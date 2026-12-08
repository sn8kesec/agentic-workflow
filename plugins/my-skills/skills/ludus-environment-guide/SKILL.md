---
name: ludus-environment-guide
description: Choose and deploy Ludus environments for Active Directory administration, endpoint management, and security monitoring. Use when a user wants a basic AD, SCCM, or Elastic lab or needs to check deployment prerequisites.
---

# Ludus Environment Guide

Use this skill to map user goals to pre-built Ludus environments and provide reliable deployment guidance.

## Workflow

1. Clarify what the user wants to learn, test, or simulate.
2. Recommend one or more pre-built environments that match that objective.
3. Check prerequisites before deploy: required templates, required Ansible roles/collections, and minimum resources.
4. Guide the deployment steps in order.
5. Provide post-deploy next actions (validation checks, docs, and common follow-up commands).

## Key Considerations

- Resource requirements vary widely; include sizing guidance in recommendations.
- Verify required templates are available on the server before starting a deploy.
- Ensure required Ansible roles and collections are installed before deploy.

## References

- Use `references/environments.md` for the environment catalog, requirements, and deployment notes.
- Use `https://docs.ludus.cloud/docs/quick-start/build-templates` to verify template setup prerequisites.

Adapted from [Bad Sector Labs’ Ludus skills](https://gitlab.com/badsectorlabs/ludus-skills/-/tree/28b2bfcf40f679811a0d681b52303a797e041442).
