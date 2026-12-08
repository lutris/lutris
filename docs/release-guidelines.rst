Release Guidelines
==================

Release and packaging automation lives in ``packaging/Makefile``. Run those
targets from the repository root, e.g. ``make -f packaging/Makefile build-source``.

Preparation
-----------
- Write changelog
- Run ``utils/release-smoke-test.sh``. It has to pass before tagging: one command,
  a few minutes, covering startup, the migrations and launching a game. It needs a
  display: run it from a desktop session or with ``xvfb-run -a``. Without one the
  client cannot start, so every check but ``--version`` fails.
- Recommended, when there is time: part A of ``docs/manual-gui-checklist.rst``
  (about 10 minutes, sandbox, a genuine first start).
- Only when the release touches installers, services or the library views: part B
  of the same checklist (about 15 minutes, your own profile after a backup).
- Create git tag: ``git tag vX.Y.Z``

GitHub Release
--------------
- Draft new release: https://github.com/lutris/lutris/releases/new
- Copy changelog to release notes

Launchpad PPA
-------------
- Check the Github action has uploaded the debs to the PPA

Website
-------
- Bump version in lutris website
- Deploy website to production

OpenSUSE Build Service
----------------------
Publishing the GitHub release uploads the sources to OBS
(https://build.opensuse.org/package/show/home:strycore:lutris/lutris) through the
``Publish to OBS`` GitHub action. Check that it ran and that the builds succeed.

To do it by hand, with ``osc`` configured for an account that can commit to the
project: ``make -f packaging/Makefile upload-obs``. It builds an unsigned source
package from ``HEAD`` into ``build/obs`` and replaces the sources of the package with:

- ``packaging/lutris.spec``
- ``build/obs/lutris*.dsc``
- ``build/obs/lutris*.tar.xz``

The package must hold a single ``.dsc``: with the one of the previous release still
there, OBS excludes every Debian-like repository.
