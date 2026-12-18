# Security

## What counts as a break

- A port that behaves differently from your C but still gets a PASS.
- An escape from the bwrap box that the port's code runs in, or getting past its limits (memory, processes, file
  size, CPU time, capabilities).
- An entry on one of the lists, or a line of the comparison rule, that hides a real difference (see Challenge an
  exemption).
- verimun-check running code from the port's bundle outside its own rules (see the README: it reads only
  rust/core/src and the API description, and never runs the bundle's scripts, harness, tests or verifier).

## Challenge an exemption

verimun-check skips some things on purpose, and each one has a written reason:
- 16 regions of the core that we believe no input reaches (lists/cjson_core_unreachable.tsv);
- 101 branch sides of your C that we believe no input reaches (lists/cjson_c_unreachable.tsv);
- which calls drop an output, which decides what counts as observed coverage (lists/cjson_observation.tsv);
- core regions that only a call which drops an output can reach (lists/cjson_core_unobserved.tsv; it has 0 entries
  for cJSON 1.7.19, but any entry added later would be an exemption too);
- the comparison rule itself (verimun-check/spec/cjson_compare_rule_r2.md).

If you think a listed region or branch can be reached, or that a line of the rule is wrong, tell us:
- Email the address below with "verimun-check exemption" in the subject.
- Name the file and the line.
- Include an input that reaches the code, or that shows the rule giving the wrong answer, if you have one.

If you are right:
- we remove the entry or fix the rule;
- we record the change in CHANGELOG.md;
- we credit you if you want to be credited.

An exemption that hides a real difference between a port and your C counts as a break (see above).

## Where to report

Email lanceshaffer@verimun.com with "verimun-check" in the subject.

## What we do

- We acknowledge your report within 3 business days.
- We fix the problem, or explain why we think it is not one.
- We credit you in the fix if you want to be credited.

There is no bounty money.
