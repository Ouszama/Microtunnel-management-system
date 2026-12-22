# Architecture: open application and private add-on

This project separates two things that are usually mixed in a contractor's own software:

- **The method**, which is engineering and arithmetic that any company can share.
- **The commercial knowledge**, which is each company's own rates, rules and records.

The method lives in this repository. The commercial knowledge never does.

## The two parts

| | Open application (this repository) | Private add-on (each company's own) |
| --- | --- | --- |
| Holds | Application, calculation engine, database structure, screens, documentation, invented sample data | Real rates, salaries, margins, finance rules, tender strategy, client and supplier data, live settings |
| Runs alone | Yes, on the sample data | No, it plugs into the open application |
| Who sees it | Anyone | Only the people that company authorises |
| Licence | Apache License 2.0 | The company's own |

A company that uses this platform keeps its add-on in a private repository of its own. Nobody needs an add-on to install, run, test or improve the open application.

## The three connection points

### 1. Rates and standards

The open code reads every figure from one settings file: production rates, hire rates, crew costs, consumables, mark-ups. This repository ships an invented sample file under `backend/app/data/sample/`. An add-on supplies the real file. No figure is written into program code.

### 2. Pricing rules

The open engine does the arithmetic: quantity, rate, duration, percentages and on/off switches. Rules that are company know-how are plug-in functions, each with a simple default in `backend/app/plugins/`. Examples:

- hire or own a machine
- crew sizing
- the search for the cheapest construction period
- finance cost from contract payment terms

An add-on replaces any default with its own function. The engine does not know or care which one it is running.

### 3. Settings and integrations

The database connection, mail, backups and document readers that depend on a company's accounts and folders are read from the environment. See `.env.example`. They are never committed.

## Rules that keep the two apart

1. No real price, rate, salary, margin, client, supplier or employee name in this repository, in code, comments, tests or sample data.
2. No secret in this repository. Settings come from the environment.
3. Records about people belong in the database and its encrypted backups only, in neither repository.
4. Tests here run on the sample data only.
5. Every pull request is scanned automatically for secrets and for forbidden file types, and reviewed by a maintainer.

## State of this design

The folder structure and the rules above are fixed. The exact form of the plug-in interface (function names and how an add-on is found at start-up) is settled when the estimate engine is published, and this page is updated then.
