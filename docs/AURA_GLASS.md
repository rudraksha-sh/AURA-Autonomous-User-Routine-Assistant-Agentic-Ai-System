# AURA Glass UI system

## Product direction

AURA Glass uses translucent, rounded panels over a quiet cool-neutral canvas. Teal signals the primary action; indigo supports secondary information. Blur is reserved for navigation and major panels. Dense details, receipts, code and approval scope use more opaque surfaces for legibility.

The public landing page follows a concise editorial path: purpose and primary action, capability discovery, lifecycle explanation, technical context, then a next step. This information architecture was informed by GoDaddy's homepage guidance to quickly explain purpose and guide visitors to an action, and its navigation guidance to group links compactly; AURA uses its own visual identity and wording. Sources: [GoDaddy homepage guidance](https://www.godaddy.com/help/design-the-homepage-42674?commerce_reseller_content=true), [GoDaddy navigation grouping](https://www.godaddy.com/help/add-a-dropdown-menu-to-my-websites-navigation-27389?preview=true).

## Tokens and surfaces

Tokens live in `frontend/app/globals.css`: light/dark canvas, elevated glass, glass border, structural border, secondary text and accent. Reusable utility surfaces are `.aura-glass`, `.aura-glass-elevated`, and `.aura-glass-solid`. The latter is used for content that should remain readable without transparency. A CSS fallback replaces backdrop blur on unsupported browsers. Focus rings use `.aura-focus`; layout grids use `.aura-bento-grid`.

| Surface | Light | Dark | Use |
| --- | --- | --- | --- |
| Canvas | Cool neutral `#F0F4F8` | Graphite `#0B1018` | Page base |
| Glass | White at 68% | Slate at 72% | Large feature panels |
| Elevated | White at 90% | Slate at 94% | Navigation, approval dialogs |
| Accent | Teal `#007F85` | Mint `#5EEAD4` | Primary action and lifecycle |
| Secondary | Indigo `#6366F1` | Indigo `#818CF8` | Supporting structure |

Controls use 10–14px radii, standard panels 20–24px and dialogs/features up to 28px. Bento layouts adapt from 12 columns to compact single/two-column mobile layouts. `prefers-reduced-motion` disables nonessential motion. The theme control supports Light, Dark and System; local preference is applied before hydration and account settings are synchronized when authenticated.

## Application surfaces

- Public home: editorial hero, purposeful asymmetrical capability grid, lifecycle strip and working registration/sign-in links.
- About AURA: architecture, ten agent responsibilities, lifecycle, governance, academic context and registered tool categories. Availability caveats are explicit.
- Authenticated shell: glass navigation/header, theme control, global approval bell, workflow approval modal and links to Approvals and Artifacts.
- Artifacts workspace: verified tenant-owned files with search, media-type filter, date sorting, text-only safe preview, download and expandable provenance.

The global approval modal consumes existing workflow and external-action APIs; it does not add a permission system. Dismissing by Escape, backdrop or close defers the current request for one hour, with the request still available in the inbox. Decisions invoke the existing version-bound API contracts.

## Validation scope and limitations

The landing/about/approval/artifact pages and global shell are new and need browser visual review at desktop, tablet and mobile sizes and in both themes. Lint and TypeScript checks should be run after changes. Automated contrast tooling does not evaluate every translucent composited surface. The page's tool list is documentation derived from the registry capability matrix, not a live availability claim. Global popup surfaces workflow plan approvals and staged action approvals; autonomy-grant and replanning-specific popup content still depend on their backend contracts and are not represented as separate approval kinds here.
