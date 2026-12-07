module M = {
    var x : bool :: private;
    proc f() : unit = {
        if (x) {
            while (true) {}
        } else {
            while (false) {}
        }
    }
    proc g() : unit = {
        while (x) {}
    }
}.
