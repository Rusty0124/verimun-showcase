"""verimun-check: a buyer-held checker for C-to-Rust translations (BV1).

It compares a port under test with the buyer's own C, through its own driver, inputs, compare rule and box.
It never runs the seller's harness, scripts or verifier. Licensed under the Apache License, Version 2.0 (LICENSE).
This package imports nothing outside its own directory.
"""

VERSION = "0.1.0-dev"
