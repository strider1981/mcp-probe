# Routing units fixture

Status: completed
Confirmed failures: 1

Distance matrix violates the shared meter invariant

The route and matrix return the same distance in meters for matched inputs.

The distances differ for two matched driving requests.

The matrix may return kilometers as meters.

Evidence: E001, E002, E003, E004

Repeat the bundled faulty synthetic fixture.

A run with zero findings does not certify server correctness.
