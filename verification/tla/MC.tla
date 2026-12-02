---- MODULE MC ----
(* The scenario TLC checks: ssh_config lists a and b; meanwhile the user adds c, adds c again
   (a double click on "Add"), removes a, and drags the cards into the order b, a. *)
EXTENDS SshConfigEdits
MCInitial == <<"a", "b">>
MCRequests == [add1 |-> [op |-> "add", arg |-> "c"],
               add2 |-> [op |-> "add", arg |-> "c"],
               remove |-> [op |-> "remove", arg |-> "a"],
               reorder |-> [op |-> "reorder", arg |-> <<"b", "a">>]]
====
