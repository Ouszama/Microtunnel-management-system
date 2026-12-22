# Security

## Reporting a problem

Please do not open a public issue for a security problem. Use GitHub's private report: the **Security** tab of this repository, then **Report a vulnerability**. You will get an answer within seven days.

## Scope

This repository holds the open application only. It contains no production settings and no real company data. If you find a secret or what looks like real commercial or personal data anywhere in this repository or its history, report it the same way so it can be removed.

## For people who run the system

- Keep settings in the environment, never in the code.
- Use a database login with the least rights the application needs.
- Put the application behind HTTPS and keep backups encrypted.
