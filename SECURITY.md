# Reporting a security issue

Contact the repository owner privately. Use **Security → Report a vulnerability** on GitHub if that option is available. Keep sensitive details out of public issues and pull requests.

Include the commit, OS, filesystem and steps to reproduce with a disposable job and a fresh state directory. Replace real commands, environment values and job output with a minimal example. The journal and commit marker can contain output from the child process.

Ritual assumes a trusted job spec, a trusted parent directory and one local user. See the [execution and storage boundaries](README.md#contracts--trust-boundaries).
