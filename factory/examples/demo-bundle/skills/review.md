# Review

Compare the diff with the plan and the glossary; list findings with file and line.

Review the whole body of work on the branch, not only the last commit. Fail for a concrete instance of:

- **Dead code**: code, imports, parameters or files that this change made unused.
- **Leftovers from earlier attempts**: abandoned approaches, commented-out code, debug output, temporary files, TODOs that were added, half-done changes.
- **Duplication**: the same logic in two places where one shared piece makes sense.
- **Shortcuts**: a hard-coded value, a swallowed error, a skipped case, a copy-paste or an unverified workaround, where doing it properly was possible in this ticket.

Missed simplicity that is only a matter of taste goes in `findings`, not in a fail.

## Kubernetes

If the repository deploys to Kubernetes and the change touches the app, its configuration, ports or deployment files, read the deployment files too. Look for: Service selectors and ports that do not match the pods; wrong or too strict probes; missing resource limits; unusable image tags; ConfigMaps, Secrets or env vars that are referenced but not defined; secrets in plain text; settings that the code needs and no manifest provides; pods that need another pod, database or migration first and do not wait for it; service names or ports that do not exist; NetworkPolicy or Ingress errors; volumes and state lost on restart; rolling updates that cannot work; config changes that trigger no rollout; missing securityContext, serviceAccount or RBAC.
