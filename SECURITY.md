# Security

## What counts as a break

- A port that behaves differently from your C but still gets a PASS.
- An escape from the bwrap box that the port's code runs in.
- verimun-check running code from the port's bundle outside its own rules (see the README: it reads only
  rust/core/src and the API description, and never runs the bundle's scripts, harness, tests or verifier).

## Where to report

Email lanceshaffer@verimun.com with "verimun-check" in the subject.

## What we do

- We acknowledge your report within 3 business days.
- We fix the problem, or explain why we think it is not one.
- We credit you in the fix if you want to be credited.

There is no bounty money.
