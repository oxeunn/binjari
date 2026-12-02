---------------------------- MODULE SshConfigEdits ----------------------------
(***************************************************************************)
(* Concurrent edits of the server list, <data dir>/ssh_config.                *)
(*                                                                           *)
(* The app serves each request on its own thread (ThreadingHTTPServer in     *)
(* src/binjari/app.py), and the poll thread (Monitor.run_forever) reads the  *)
(* same file every 10 s. The file is modeled as the sequence of plain        *)
(* `Host` aliases it lists; each action below is one step the code takes     *)
(* without another thread able to get in between.                            *)
(*                                                                           *)
(*   add_server     (inventory.py)  Check: load_servers() reads the file and  *)
(*                                  refuses a duplicate. Append: open("a")    *)
(*                                  writes the new block at the end.          *)
(*   remove_server  (inventory.py)  Check: load_servers() reads. Read:        *)
(*                                  path.read_text() reads again. Truncate +  *)
(*                                  Write: path.write_text() empties the file *)
(*                                  first, then writes the kept lines.        *)
(*   reorder_servers(inventory.py)  Read: path.read_text(), refusing a list   *)
(*                                  that does not name every server. Truncate *)
(*                                  + Write: path.write_text().               *)
(*   update_server  (inventory.py)  Check: load_servers() refuses a missing  *)
(*                                  server or a new alias already in use.     *)
(*                                  Read: path.read_text(). Write: the block  *)
(*                                  renamed in place. Only renames are        *)
(*                                  modeled; other fields leave the list as   *)
(*                                  it was.                                   *)
(*   poll           (app.py Monitor.poll_once -> load_servers)  Read. A server *)
(*                                  missing from that read is "forgotten" by  *)
(*                                  Prober._forget: its failure record (and   *)
(*                                  so its backoff) and connection are gone.  *)
(*                                                                           *)
(* The proposed fix has two parts, each a constant:                          *)
(*   LOCKED       every edit runs whole under one inventory lock;            *)
(*   ATOMIC_WRITE the file is replaced atomically (write a temporary file,   *)
(*                then os.replace), so a reader sees the old list or the new.*)
(***************************************************************************)
EXTENDS Naturals, Sequences, FiniteSets, TLC

CONSTANTS
    Initial,    \* the aliases in ssh_config at the start, e.g. <<"a", "b">>
    Requests,   \* [id |-> [op |-> "add"|"remove"|"reorder"|"rename", arg |-> alias, order, or <<from, to>>]]
    LOCKED,       \* TRUE: one lock around each whole edit (the code has none)
    ATOMIC_WRITE  \* TRUE: os.replace of a finished temporary file (the code uses write_text)

Ids == DOMAIN Requests
Range(s) == {s[i] : i \in 1..Len(s)}
Without(s, x) == SelectSeq(s, LAMBDA y : y # x)
Rename(s, x, y) == [k \in 1..Len(s) |-> IF s[k] = x THEN y ELSE s[k]]

VARIABLES
    file,       \* the aliases currently in ssh_config, in order
    pc,         \* each request's next step ("done" when finished)
    snap,       \* what each request last read
    result,     \* "ok" or "refused" once a request finishes
    reads,      \* every list the poll thread has read
    lockHolder  \* LOCKED only: the request holding the inventory lock, or "none"

vars == <<file, pc, snap, result, reads, lockHolder>>

Init ==
    /\ file = Initial
    /\ pc = [i \in Ids |-> "check"]
    /\ snap = [i \in Ids |-> <<>>]
    /\ result = [i \in Ids |-> "pending"]
    /\ reads = {}
    /\ lockHolder = "none"

Finish(i, r) == /\ pc' = [pc EXCEPT ![i] = "done"] /\ result' = [result EXCEPT ![i] = r]
Goto(i, step) == pc' = [pc EXCEPT ![i] = step]

\* LOCKED: a request takes the lock on its first step and keeps it until it finishes.
MayRun(i) == ~LOCKED \/ lockHolder \in {"none", i}
Hold(i) == lockHolder' = IF LOCKED THEN i ELSE lockHolder
Release == lockHolder' = "none"

(* add_server ------------------------------------------------------------- *)
AddCheck(i) ==
    /\ Requests[i].op = "add" /\ pc[i] = "check" /\ MayRun(i)
    /\ IF Requests[i].arg \in Range(file)
       THEN Finish(i, "refused") /\ Release /\ UNCHANGED <<file, snap>>
       ELSE Goto(i, "append") /\ Hold(i) /\ UNCHANGED <<file, snap, result>>
    /\ UNCHANGED reads

AddAppend(i) ==
    /\ Requests[i].op = "add" /\ pc[i] = "append" /\ MayRun(i)
    /\ file' = Append(file, Requests[i].arg)
    /\ Finish(i, "ok") /\ Release /\ UNCHANGED <<snap, reads>>

(* remove_server ---------------------------------------------------------- *)
RemoveCheck(i) ==
    /\ Requests[i].op = "remove" /\ pc[i] = "check" /\ MayRun(i)
    /\ IF Requests[i].arg \notin Range(file)
       THEN Finish(i, "refused") /\ Release /\ UNCHANGED <<file, snap>>
       ELSE Goto(i, "read") /\ Hold(i) /\ UNCHANGED <<file, snap, result>>
    /\ UNCHANGED reads

RemoveRead(i) ==
    /\ Requests[i].op = "remove" /\ pc[i] = "read" /\ MayRun(i)
    /\ snap' = [snap EXCEPT ![i] = Without(file, Requests[i].arg)]
    /\ Goto(i, IF ATOMIC_WRITE THEN "write" ELSE "truncate")
    /\ UNCHANGED <<file, result, reads, lockHolder>>

(* reorder_servers -------------------------------------------------------- *)
ReorderRead(i) ==
    /\ Requests[i].op = "reorder" /\ pc[i] = "check" /\ MayRun(i)
    /\ IF Range(Requests[i].arg) # Range(file) \/ Len(Requests[i].arg) # Len(file)
       THEN Finish(i, "refused") /\ Release /\ UNCHANGED <<file, snap>>
       ELSE /\ snap' = [snap EXCEPT ![i] = Requests[i].arg]
            /\ Goto(i, IF ATOMIC_WRITE THEN "write" ELSE "truncate") /\ Hold(i)
            /\ UNCHANGED <<file, result>>
    /\ UNCHANGED reads

(* update_server, renaming arg[1] to arg[2] ---------------------------------- *)
RenameCheck(i) ==
    /\ Requests[i].op = "rename" /\ pc[i] = "check" /\ MayRun(i)
    /\ IF Requests[i].arg[1] \notin Range(file) \/ Requests[i].arg[2] \in Range(file)
       THEN Finish(i, "refused") /\ Release /\ UNCHANGED <<file, snap>>
       ELSE Goto(i, "read") /\ Hold(i) /\ UNCHANGED <<file, snap, result>>
    /\ UNCHANGED reads

RenameRead(i) ==
    /\ Requests[i].op = "rename" /\ pc[i] = "read" /\ MayRun(i)
    /\ snap' = [snap EXCEPT ![i] = Rename(file, Requests[i].arg[1], Requests[i].arg[2])]
    /\ Goto(i, IF ATOMIC_WRITE THEN "write" ELSE "truncate")
    /\ UNCHANGED <<file, result, reads, lockHolder>>

(* path.write_text(): empty the file, then write. Shared by remove and reorder. *)
Truncate(i) ==
    /\ pc[i] = "truncate" /\ ~ATOMIC_WRITE /\ MayRun(i)
    /\ file' = <<>>
    /\ Goto(i, "write") /\ UNCHANGED <<snap, result, reads, lockHolder>>

Write(i) ==
    /\ pc[i] = "write" /\ MayRun(i)
    /\ file' = snap[i]
    /\ Finish(i, "ok") /\ Release /\ UNCHANGED <<snap, reads>>

(* The poll thread's load_servers(); it takes no lock. *)
Poll ==
    /\ file \notin reads
    /\ reads' = reads \cup {file}
    /\ UNCHANGED <<file, pc, snap, result, lockHolder>>

Next ==
    \/ \E i \in Ids : AddCheck(i) \/ AddAppend(i) \/ RemoveCheck(i) \/ RemoveRead(i)
                      \/ ReorderRead(i) \/ RenameCheck(i) \/ RenameRead(i) \/ Truncate(i) \/ Write(i)
    \/ Poll

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
(* Properties *)

Done == \A i \in Ids : pc[i] = "done"
\* A successful rename removes its old alias and adds its new one.
OkIds(op) == {j \in Ids : Requests[j].op = op /\ result[j] = "ok"}
Added == {Requests[i].arg : i \in OkIds("add")} \cup {Requests[i].arg[2] : i \in OkIds("rename")}
Removed == {Requests[i].arg : i \in OkIds("remove")} \cup {Requests[i].arg[1] : i \in OkIds("rename")}
NeverRemoved == Range(Initial) \ ({Requests[i].arg : i \in {j \in Ids : Requests[j].op = "remove"}}
                                  \cup {Requests[i].arg[1] : i \in {j \in Ids : Requests[j].op = "rename"}})

\* A server whose add succeeded is still listed once every request has finished (unless removed).
NoLostServer == Done => (Added \ Removed) \subseteq Range(file)

\* A server whose removal succeeded is not listed again (unless added back).
NoResurrectedServer == Done => (Removed \ Added) \cap Range(file) = {}

\* No alias is listed twice, which would make two cards with one name.
NoDuplicate == Len(file) = Cardinality(Range(file))

\* The poll thread never reads a list missing a server nobody removed; such a read makes
\* Prober._forget drop that server's backoff, so a failing server could be retried at once.
PollSeesEveryServer == \A r \in reads : NeverRemoved \subseteq Range(r)

TypeOK ==
    /\ \A i \in Ids : pc[i] \in {"check", "append", "read", "truncate", "write", "done"}
    /\ lockHolder \in Ids \cup {"none"}
=============================================================================
