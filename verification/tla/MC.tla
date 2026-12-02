---- MODULE MC ----
(* The scenario TLC checks: ssh_config lists a, b, and z (which no request touches); meanwhile the user adds c, adds c again
   (a double click on "Add"), removes a, drags the cards into the order b, z, a, and renames b to c
   (the name the adds want). *)
EXTENDS SshConfigEdits
MCInitial == <<"a", "b", "z">>
MCRequests == [add1 |-> [op |-> "add", arg |-> "c"],
               add2 |-> [op |-> "add", arg |-> "c"],
               remove |-> [op |-> "remove", arg |-> "a"],
               reorder |-> [op |-> "reorder", arg |-> <<"b", "z", "a">>],
               rename |-> [op |-> "rename", arg |-> <<"b", "c">>]]
====
