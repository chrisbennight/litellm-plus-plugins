# Security policy

## Reporting a vulnerability

Please report security problems privately through GitHub:
[report a vulnerability](https://github.com/chrisbennight/litellm-plus-plugins/security/advisories/new).
Do not open a public issue, pull request, or discussion about it.

Include what you found, how to reproduce it, which version or commit you tested, and the impact
you expect. The maintainer will acknowledge the report, keep you informed while it is fixed, and
credit you in the advisory unless you prefer otherwise.

## Scope

This policy covers the code and configuration in this repository: the plug-ins, their
configuration, and the deployment examples.

Problems in LiteLLM itself should go to the LiteLLM project, following its
[security policy](https://github.com/BerriAI/litellm/security/policy). If you are not sure where a
problem belongs, report it here and we will help route it.

The behaviour tests under `tests/` start throwaway containers with fixed test keys on a network
with no internet access. They are not meant for production use.

## Supported versions

The project has not published a release yet. Once it does, security fixes go into the latest
release.
