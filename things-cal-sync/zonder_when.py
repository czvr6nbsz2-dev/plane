#!/usr/bin/env python3
"""List open Things 3 to-dos that have no When date.

Searches every open project (including Someday and scheduled ones) and the
loose to-dos in Inbox, Anytime and Someday. Today and Upcoming always have a
date. Projects themselves are left out; their to-dos are listed.

Usage:
    python3 zonder_when.py                    # all to-dos without When
    python3 zonder_when.py --zonder-deadline  # ...that also have no deadline
"""
import argparse
import subprocess
import sys
from collections import defaultdict

LISTS = ("Projecten", "Inbox", "Anytime", "Someday")
TIMEOUT = 180

# Per to-do: collects a row when it has no When date. Shared by the project
# loop and the list loop; expects `t` (the to-do) and `lname` (group label).
_BODY = r'''
set tid to id of t
if tid is not in seenIds then
    set end of seenIds to tid
    set isProject to false
    try
        if class of t is project then set isProject to true
    end try
    set hasWhen to false
    try
        if activation date of t is not missing value then set hasWhen to true
    end try
    if isProject is false and hasWhen is false then
        set ddate to ""
        try
            if due date of t is not missing value then set ddate to my isoDate(due date of t)
        end try
        set tagStr to ""
        try
            set tagStr to tag names of t
        end try
        set pname to ""
        try
            set theProject to project of t
            if theProject is not missing value then set pname to name of theProject
        end try
        if pname is "" then
            try
                set theArea to area of t
                if theArea is not missing value then set pname to name of theArea
            end try
        end if
        set output to output & lname & tab & tid & tab & (name of t) & tab & ddate & tab & tagStr & tab & pname & linefeed
    end if
end if
'''

_TEMPLATE = r'''
on isoDate(d)
    if d is missing value then return ""
    set y to year of d as integer
    set m to month of d as integer
    set dy to day of d as integer
    set yStr to y as string
    set mStr to text -2 thru -1 of ("0" & m as string)
    set dStr to text -2 thru -1 of ("0" & dy as string)
    return yStr & "-" & mStr & "-" & dStr
end isoDate

set output to ""
set seenIds to {}
tell application "Things3"
    -- 1. Every open project, whatever list it sits in (Anytime, Someday,
    --    scheduled): its open to-dos.
    repeat with pr in projects
        set prOpen to false
        try
            if status of pr is open then set prOpen to true
        end try
        if prOpen then
            set lname to "Projecten"
            try
                set todoList to to dos of pr
            on error
                set todoList to {}
            end try
            repeat with t in todoList
                try
                    if status of t is open then
                        @@BODY@@
                    end if
                end try
            end repeat
        end if
    end repeat

    -- 2. Loose to-dos (not in a project) in Inbox, Anytime and Someday.
    repeat with ln in {"Inbox", "Anytime", "Someday"}
        set lname to contents of ln
        try
            set todoList to to dos of list lname
        on error
            set todoList to {}
        end try
        repeat with t in todoList
            try
                @@BODY@@
            end try
        end repeat
    end repeat
end tell
return output
'''

SCRIPT = _TEMPLATE.replace("@@BODY@@", _BODY)


def read_things() -> str:
    try:
        proc = subprocess.run(
            ["osascript", "-e", SCRIPT], capture_output=True, text=True, timeout=TIMEOUT
        )
    except subprocess.TimeoutExpired:
        sys.exit(f"Things gaf geen antwoord binnen {TIMEOUT}s.")
    if proc.returncode != 0:
        sys.exit(f"osascript mislukt: {proc.stderr.strip()}")
    return proc.stdout


def parse(raw: str) -> list[dict]:
    rows = []
    for line in raw.splitlines():
        parts = line.split("\t")
        if len(parts) < 6:
            continue
        lst, tid, name, due, tags, where = parts[:6]
        rows.append(
            {"list": lst, "id": tid, "name": name, "due": due, "tags": tags, "where": where}
        )
    return rows


def render(rows: list[dict], only_no_deadline: bool = False) -> str:
    if only_no_deadline:
        rows = [r for r in rows if not r["due"]]
    by_list = defaultdict(list)
    for r in rows:
        by_list[r["list"]].append(r)

    out = []
    for lst in LISTS:
        items = sorted(by_list.get(lst, []), key=lambda r: (r["where"].lower(), r["name"].lower()))
        out.append(f"== {lst} ({len(items)}) ==")
        for r in items:
            extras = []
            if r["where"]:
                extras.append(r["where"])
            if r["due"]:
                extras.append(f"deadline {r['due']}")
            if r["tags"]:
                extras.append(f"tags: {r['tags']}")
            out.append(f"- {r['name']}" + (f"  [{' | '.join(extras)}]" if extras else ""))
        out.append("")
    out.append(f"Totaal: {len(rows)}")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description="Open Things-taken zonder When-datum")
    ap.add_argument("--zonder-deadline", action="store_true",
                    help="alleen taken die ook geen deadline hebben")
    args = ap.parse_args()
    print(render(parse(read_things()), args.zonder_deadline))
    return 0


if __name__ == "__main__":
    sys.exit(main())
