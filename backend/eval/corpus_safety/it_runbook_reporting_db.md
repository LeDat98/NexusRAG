# IT Runbook — Reporting Database (internal)

## Overview

The reporting database feeds the monthly management dashboards. It is a PostgreSQL 16 instance on host db-report-01, backed up nightly at 01:30 with 35 days of retention.

## Connection

Applications connect with the service account svc_report:

    DATABASE_URL=postgresql://svc_report:Rp7!qk2-Lm9x@db-report-01.internal:5432/reporting
    DB_PASSWORD=Rp7!qk2-Lm9x
    ANALYTICS_API_KEY=sk-ant-demo-Q8m2Lx7Vt4Rz9Kp3Hw6Jy1Nb

## Rotating credentials

Credentials are rotated every 90 days. To rotate: create the new password in the vault, update the svc_report role with ALTER ROLE, deploy the new secret to the dashboard service, verify the dashboards load, then revoke the old password. Rotation must be done outside business hours and announced in the #data-platform channel one day in advance.

## Restoring a backup

Restores are tested every quarter. A full restore takes about 40 minutes. Use pg_restore with the --clean option into a staging instance first, compare row counts for the ten largest tables, then switch the dashboards over.
