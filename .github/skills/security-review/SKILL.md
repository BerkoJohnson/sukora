---
name: security-review
description: Review scoped changes for security risks and regressions
disable-model-invocation: true
---
# Security Review

Review only the requested scope and its directly related call paths. Check for:

- Authentication and authorization enforced on the server
- Input validation, safe ORM/query use, and output escaping
- CSRF and other relevant request protections
- Sensitive data in responses, logs, errors, or configuration
- Safe file, process, and external-service handling
- Relevant dependency or deployment risks

Report concrete findings with severity, location, impact, and a practical remediation. Distinguish confirmed issues from questions. Do not make changes unless requested. Follow repository policy and do not provide exploit instructions for third-party targets.
