# VM Recovery Playbook

A standalone offline checklist and drill verifier. Point it at a backup
inventory export and a completed recovery drill. It ranks eligible backups,
compares recorded recovery time (RTO) and recovery point age (RPO) with explicit
objectives, and returns review reasons and suggested manual steps.

    python vm_recovery.py inventory.json drill.json

Requires Python 3.10+, standard library only. No credentials, network
traffic, hypervisor access, backup extraction, or VM changes. “Passed” is a
judgment about **supplied records**, not confirmation that a real backup or
service works. Evidence references are required for passed verification
records but are not opened or validated by the CLI. Use synthetic or properly
sanitized authorized records in public demos.

- Timestamps need seconds and an explicit time zone. Mixed offsets are compared in UTC.
- Eligible backup: inventory says available, its recovery point does not
  follow the outage, completion does not follow recovery start, and
  recorded verification passed by recovery start.
- RTO measurement: outage to recorded service verification. RPO measurement:
  outage to the recovery point used. At the objective limit is within target.
- The report recommends the newest eligible recovery point. Check its RPO
  flag before selecting it. It measures the actual chosen backup separately.
- Exit 0: recorded checks and objectives pass; 1: valid report with review
  reasons; 2: invalid or unreadable input.

## Exercise

Run the fixture. Explain why the most recent backup is excluded, the older
eligible backup is outside the RPO, and SYN-BEST is recommended. In a copy of
the drill record, change service verification to 01:51Z and set data to false.
Rerun and identify both review reasons. No real VM is needed.

    python -m unittest discover -v
