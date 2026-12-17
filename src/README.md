# `src/` - the wiki code

Everything here is content that ends up pasted into a Wikidot page, plus the userscripts
that a reader installs. Nothing here is tooling; the tooling is in `tools/`.

```text
src/
  themes/       one .css file per theme
  components/   reusable page components and FTML snippets
  userscripts/  Tampermonkey/Greasemonkey scripts
```

## themes/

A theme is a single CSS file, `stylelint`-clean, composed the way the engine composes it:
`@import url(...)` at the top, pointing at a page that exists on the target site. A theme
here is not a file to upload; it is the text of a Wikidot page, so the file carries exactly
what will be pasted and nothing that only a build step would understand.

Keep the selectors the wiki emits (`#page-content`, `#main-content`, `#header`) untouched
unless the change is the point of the theme - they belong to the engine, not to us.

## components/

A component is one page fragment. Its first block states the parameters it accepts, because
`[[include]]` arguments are positional by name and a component with undocumented parameters
is a component nobody reuses:

```text
[[include :scp-vn:component:my-card | title=Tiêu đề | body=Nội dung ]]
```

Anything depending on `[[module ListPages]]` or `[[module CSS]]` renders only on the live
site, so its verification is a sandbox page, not a local check.

## userscripts/

Match the `SCP-VN-Tech` convention: a `@match` list scoped to the site, no jQuery, no
credential handling, and a header comment that states what the script changes on the page.
A userscript runs in a reader's browser with their session - it never asks for a password
and never writes to a page.
