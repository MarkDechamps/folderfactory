# Folderfactory

A tool in which a developer draws how their work gets built, step by step, and AI agents then do that work on an existing code base, with automated tests as proof.

How to write an entry: plain words, for someone who is not a programmer (the "wait, what?" rules). First say what the thing is, then why it exists or what it means for you. No class names, file names, code or tool names. One or two short sentences.

## Language

**Factory**:
The whole tool: the place where you draw the steps, the engine that runs them, and the part that learns from each run. It is what turns a ticket into finished, tested work.
_Avoid_: Pipeline, platform

**Flow**:
The drawing of how your work gets built: the steps and the order between them. You change it as the project goes on, and the factory follows it.
_Avoid_: Build cycle, workflow, pipeline

**Node**:
One step in a Flow, such as "plan", "write the code" or "review". Each step can be set up on its own.
_Avoid_: Step, stage, task

**Run**:
One time the factory works through a Flow for one ticket. Everything that happens for that ticket belongs to its Run.
_Avoid_: Job, build, execution

**Gate**:
A step where the work stops and waits for a person to approve or answer. It keeps people in control of the decisions that matter.
_Avoid_: Checkpoint, approval step

**Review**:
A step where a second AI, with its own instructions, checks the work, for example for mistakes or security problems. A second opinion catches what the first one missed.
_Avoid_: Check, audit

**Skill file**:
A written set of instructions that tells an AI agent how to do a kind of work. Changing it changes how the agent works next time.
_Avoid_: Prompt, rules file

**Memory file**:
A note per task of what is done, what was decided and what comes next. With it, work that stopped can go on where it stopped.
_Avoid_: Notes, state dump

**Retro**:
A step after the work that looks back and makes the factory better for the next tickets. It is how the factory learns.
_Avoid_: Post-mortem, reflection

**Automation retro**:
A retro that finds work the AI keeps doing the same way and replaces it with a small, fixed script. The script does it for free and the same way every time.
_Avoid_: Script generation

**Lesson retro**:
A retro after a review that changes the instructions so the same mistakes do not come back.
_Avoid_: Feedback loop

**Skill retro**:
A retro that checks whether the instructions are still correct and removes what no longer helps. Without it, the instructions only grow.
_Avoid_: Skill cleanup

**Acceptance criterion**:
One condition a ticket must meet to be done, written so a test can check it. Every one of them gets an automated test, so "done" is proven, not claimed.
_Avoid_: Requirement, AC

**Project**:
One piece of software the factory works on, with its ticket board, code bases, Flow, word list, instructions and lessons learned.
_Avoid_: Workspace (different thing), account

**Project home**:
The folder that holds everything about one Project: its Flow, instructions, scripts, the history of its Runs and its list of code bases. Changes to it are kept, so you can see what changed and go back.
_Avoid_: Config repo

**Workspace**:
The folder of one ticket, with its own copy of the code bases it will change. Tickets never get in each other's way.
_Avoid_: Sandbox, checkout

**Change repository**:
A code base that a ticket is allowed to change.
_Avoid_: Target repo

**Reference repository**:
A code base that the Project works together with but never changes. Each ticket gets a fresh, read-only copy of it, so the AI can read how the parts fit. You add one on the Settings page.
_Avoid_: Dependency repo, extra repo, context repo

**Domain retro**:
A retro that adds to the Project's word list and records its decisions, so the factory understands the business better with every ticket.
_Avoid_: Glossary update

**Run record**:
Everything kept about one Run: where it is, what happened, its notes, its logs and what it made. You can follow or check a Run afterwards from it.
_Avoid_: Run state, run folder

**Node attempt**:
One try at one step of a Run; a step can be tried more than once. The factory saves its progress after each try, so a failure only repeats that step.
_Avoid_: Step run, try

**Flow snapshot**:
The copy of the Flow that a Run uses, taken when the Run starts. Changing the Flow later does not change a Run that is already going.
_Avoid_: Flow copy

**Replay**:
Doing one step again with exactly what it got the first time, on the side, to see whether a change makes it better. Nothing real is touched.
_Avoid_: Rerun

**Usage ledger**:
The record of what each step used: which AI model, how much text and what it cost. It tells the factory when to slow down and shows where the money goes.
_Avoid_: Usage log

**Billing mode**:
How the AI is paid for in one installation: per use, or with a fixed subscription.
_Avoid_: Plan

**Quality tier**:
How careful a step must be. An important step always gets the best AI and is never rushed; a simple step may use a cheaper one.
_Avoid_: Priority

**Intake**:
The part of the factory that looks for tickets it can pick up and starts their Runs.
_Avoid_: Poller, queue

**Triage**:
A first look at a ticket before work starts, to see whether it is ready. The answer is: ready, needs answers, too big, or rejected.
_Avoid_: Screening

**Autonomy rung**:
How much a Project lets the factory do by itself: only by hand, suggest, do it, or do it all alone. A Project moves up as it trusts the factory more.
_Avoid_: Trust level

**Claim**:
A mark on a ticket, in the factory and on the ticket board, that a Run is working on it. It runs out after a while, so a stuck Run does not block the ticket for ever.
_Avoid_: Lock

**Evidence bundle**:
The proof of one Run, put together by a script: what was tested, the results and a report. This is what gets posted on the ticket.
_Avoid_: Test report

**Trace matrix**:
The overview of each acceptance criterion, its tests, and whether each test failed first, passes now and is proven.
_Avoid_: Coverage table

**Red-check**:
A check before any code is written that every new test fails, for the right reason. A test that already passes cannot prove that the new code works.
_Avoid_: Red phase

**Proof kind**:
How one acceptance criterion is proven. Change: new behaviour, its test fails first. Guard: it already works, its test keeps it working. Review: no test can see it, so the review confirms it.
_Avoid_: Characterization flag

**Senior check**:
A step that looks at why work keeps being sent back and decides what to do: better instructions, check again, plan again, or ask a person. People are only asked when it is really needed.
_Avoid_: Auto-escalation

**Proof**:
The check after the change is merged that each acceptance criterion works in a short-lived test setup of the real system.
_Avoid_: Smoke test

**Inbox item**:
Something that needs your attention: an approval, a question, a chat or a message to read. Each has its own conversation.
_Avoid_: Notification, task

**Thread**:
The conversation of one inbox item. Messages are only added, never changed or removed.
_Avoid_: Conversation

**Turn result**:
How a step that talks with you ends its turn: done, needs your input, or stuck.
_Avoid_: Response

**Gate plan**:
Where a Project wants the work to stop for a person: careful, balanced or hands-off. The factory suggests one after asking you questions.
_Avoid_: Approval policy

**Escalation item**:
An inbox item the factory raises by itself because something unexpected happened.
_Avoid_: Alert

**Review pack**:
The summary on an approval card that tells you everything you need to decide, without opening anything else.
_Avoid_: Summary

**Baseline**:
How a code base builds and tests before a Run changes it. It shows what was already broken, so the Run is not blamed for it.
_Avoid_: Initial state

**Known red**:
Tests that already failed when the Project was set up. They are set aside, do not have to pass, and are listed in the proof so nobody forgets them.
_Avoid_: Ignored tests

**Cache clone**:
The factory's own read-only copy of a code base. New tickets start from it, so they do not have to download the whole code base again.
_Avoid_: Mirror

**Diff bundle**:
All the changes of one ticket across all its code bases, shown together to the review. A change that spans several code bases is reviewed as one.
_Avoid_: Patch set

**Sandbox profile**:
A fixed set of limits for a step: which websites it may reach, which folders and secrets it may use, and how much it may use. A step can only tighten these limits.
_Avoid_: Container config

**Runner container**:
A closed-off space, started by the factory, where the bigger tests run. The AI agent cannot start or control it.
_Avoid_: Test container

**Model gateway**:
The go-between that holds the keys to the AI service and adds them to each request. The AI agent never sees the keys.
_Avoid_: Key proxy

**Secret reference**:
A name that stands for a secret, such as a password. The secret itself is only filled in at the last moment, so it is never written down with the Project.
_Avoid_: Credential

**Retro ledger**:
The list of every change a retro made, with why, what it was compared with, and whether it stayed.
_Avoid_: Retro log

**Probation**:
The time after a retro change goes live in which the factory watches whether the work got worse. If it did, the change can be undone.
_Avoid_: Trial period

**Lesson case**:
A recorded example of a mistake that must not happen again. A changed instruction is tried on it to prove it still avoids the mistake.
_Avoid_: Test case

**Flow proposal**:
A change to the Flow that a retro suggests. Nothing changes until the Flow's owner says yes.
_Avoid_: Suggestion

**Follow-up**:
The part of a Run from the moment the change is offered for merging until it is merged and proven.
_Avoid_: PR babysitting

**PR watch**:
The step that keeps checking a change offered for merging and tells the Run when something happens to it, such as a remark or an approval.
_Avoid_: PR poller

**Request changes**:
The review decision with which a colleague says that the change must be changed before it can merge. Only this makes the factory change code after the change is offered for merging: it reads the whole discussion on the change, makes what was asked, and asks a person when the discussion is not clear. A comment or a question without it gets an answer, but no change, so colleagues can discuss freely.
_Avoid_: changes requested status, CR

**Failure ladder**:
The same steps for every failure, before and after merging: try again, fix it, and if that does not work, stop or undo the change.
_Avoid_: Retry policy
