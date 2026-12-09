---
name: groom
description: "Clean and rank the project's backlog when the operator asks, then offer what to work on. Use for 'groom', 'review the backlog' or 'what should we work on'. It proposes; nothing changes in the tracker without the operator's yes."
---

# Groom

Run by hand. Nothing here is scheduled. The unit is an outcome: something the user can do, that one action of theirs proves.

0. **Bet.** Find the product doc's current bet: who it is for, the job, how we will know it worked, what we will not do. None: draft two lines from the tickets, show them first and ask them in the one question.
1. **Snapshot, then read all of it.** Write every open ticket in full to `.artifacts/groom/<date>/`, one file each, plus an index (id, status, priority, dates, title). Close dates too when the tracker has them; if not, say the share of closes cannot be measured. A list that truncates or pages is not the backlog: page on until the count matches the total. Run `scripts/git-evidence` for the commits that name each id, whether they are on the integration branch and the first tag. Read every ticket from the snapshot. A ticket not read gets no verdict: name it; so does one whose body ends cut ("truncated"): judge it by the code and say so. With over 80 tickets, split the reading among parallel readers and merge their lines.
2. **One verdict per ticket, one line each:** KEEP, CANCEL, DELIVERED, SHIPPED, FOLD into another ticket, PARK
   until a date, or ESCALATE.
   - CANCEL only with evidence you can name: a duplicate of an open ticket, or contradicted by a
     recorded decision. Say which one.
   - DELIVERED is work already on the integration branch: its commit is an ancestor of it (`git-evidence` finds it and runs `git merge-base --is-ancestor`). Move it to review
     with the commit and PR in a comment, never to canceled: done follows `ticket`.
     A commit naming the ticket does not prove its criteria, and one that only names it in a branch or an archive does not prove it was built; say what you did not check.
   - SHIPPED is a ticket in review whose commit is in a published release (`git tag --contains`). Propose done, with the version and
     SHA in a comment; without a delegated release policy the operator's yes is the acceptance.
   - REOPEN is a Done ticket whose outcome the user still cannot do: say which.
   - Every piece open over 14 days of a started outcome gets FINISH or DROP with its reason. Dropping is a valid decision and is written down.
   - Real movement is a creation, a status, title or priority change, or a commit; last-updated time and bot comments are not (bulk edits reset them).
   - PARK proposes the date (when the blocker should clear, else 30 days) and writes it with the reason in the tracker (a label or a comment). The next groom skips it until then.
3. **Ready check** for what stays on top. Ready means you read the code it touches and it has a
   goal that starts "So the user can <outcome>" (internal work: "Enables: <outcome>", otherwise it is maintenance), `Touches:` and an observable `Done when:`. Write missing ones from the code, or say it is not ready. "Nobody declared a blocker" is not ready.
4. **Group and rank.** Group the open tickets by outcome, read from their text; write each outcome as a sentence a user
   action proves. Rank: first the next piece of an outcome already started, the one with the fewest pieces missing; then the bet's value for the cost; then what it
   unblocks; priority and risk break ties. Finish a started outcome before opening another. Never offer a parked ticket, one with a PR or a live worker, or one too big
   for one worker: split it into pieces that each reach the user alone.
5. **Offer, in this order, for a reader who has not seen the backlog.** Ticket ids go last, in brackets; say what the user gets, never "slice" or "worker".
   1. *Where we stand*: three lines. What reached users since last time, what is stuck, what waits for the operator; the outcomes started and delivered, and the shares of closes tied to an outcome and of maintenance.
   2. *The options in one table*, the same rows for each: what changes for the user, the pain it fixes today, how visible it is, the work, what can go wrong, what waits meanwhile.
   3. *Why this one and not the others*: two lines, comparing.
   4. *One question*, asked with the "Ask the user" action in `jstack`, recommended first. Every ESCALATE goes in it; the other decisions owed go in as groups by topic, each with your recommended answer and one yes for the group. What you will tidy yourself (closing delivered tickets, parks, folds) is listed apart and takes one yes.
6. **Apply** every change to the tracker only after the operator says yes: cancels, folds, parks, moves to review or done, and
   the `Touches:` and `Done when:` text you wrote in step 3. The chosen tickets go to `wave`.
