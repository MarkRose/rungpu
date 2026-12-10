# Security policy

rungpu handles API keys for several cloud providers and rents machines that cost money, so security reports are welcome.

**Please report a vulnerability privately** (GitHub: the repository's *Security* tab, then *Report a vulnerability*), not as a
public issue. Include what you did, what you expected and what happened. Do not include real API keys or tokens: use
made-up values, and rotate any real key you may have exposed while investigating.

Things that count as security bugs here:

* an API key or cloud credential sent anywhere except its own provider's API, or written to a log, `run.json`, a command
  line, a synced file or a rented machine;
* a way for data from a provider API or from a rented machine to run commands on your computer or overwrite files outside
  the results directory;
* a way for rungpu to create, touch or destroy machines whose names do not start with `rungpu-`;
* a failure path that leaves a machine running and billing without saying so.

Known and documented limitations (see the README's safety model), which are not vulnerabilities: ssh host keys are not
checked, machines you rent can see everything you put on them, and the key-leak guard is a literal text match.

Only the latest release is supported.
