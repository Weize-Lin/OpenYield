---
name: OpenYield
description: Light semiconductor research workbench with graphite type and violet controls.
colors:
  primary: "#594dfe"
  primary-hover: "#463bda"
  primary-soft: "#eeedff"
  navigation-selected: "#ecebfd"
  canvas: "#fefefe"
  sidebar: "#f8f8fb"
  surface: "#fff"
  ink: "#17191e"
  muted: "#626977"
  border: "#e8e9ef"
  focus: "#7164ff"
typography:
  headline:
    fontFamily: '"Segoe UI", "Microsoft YaHei", system-ui, sans-serif'
    fontSize: "28px"
    fontWeight: 650
    letterSpacing: "-.7px"
  title:
    fontSize: "21px"
    fontWeight: 620
  body:
    fontFamily: '"Segoe UI", "Microsoft YaHei", system-ui, sans-serif'
    fontSize: "15px"
  label:
    fontSize: "13px"
    fontWeight: 500
  code:
    fontFamily: 'Consolas, "Cascadia Code", monospace'
    fontSize: "12px"
rounded:
  control: "7px"
  group: "8px"
  card: "10px"
spacing:
  compact: "8px"
  field: "12px"
  control: "16px"
  group: "18px"
  section: "24px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.surface}"
    rounded: "{rounded.control}"
    padding: "10px 16px"
  button-primary-hover:
    backgroundColor: "{colors.primary-hover}"
  card:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.card}"
    padding: "26px"
---

# Design System: OpenYield

## Overview

**Creative North Star: "The Semiconductor Research Desk"**

A light, precise Operate workspace. Graphite text carries dense Chinese and technical content; violet identifies actions and selection. Circuit drawings and analytical charts are native SVG, with no raster decoration.

**Key Characteristics:**

- Quiet chrome and compact engineering controls.
- Progressive disclosure for detailed parameters and evidence.
- Actual values, states and provenance remain legible alongside charts.

This records the final cascade in `style.css`, supported by `index.html`, `workbench-ui.js` and `app.js`. The stylesheet retains legacy declarations beneath later light-theme and composition overrides; those earlier navy/cyan declarations are not normative tokens.

## Colors

### Primary

Violet connects primary actions, selected controls, links and the chip identity. Soft violet supports selected regions without competing with data.

### Neutral

The near-white canvas, white cards and cool sidebar establish subtle surface separation. Graphite is the reading color; muted gray carries supporting text and thin neutral borders define groups.

**The Selection Rule.** Selected navigation combines a tinted background, violet text and increased weight. Preserve visible selection beyond hue alone.

Charts use a separate categorical sequence (`#606577`, `#6252f9`, `#00a5e4`, `#a464f6`, `#c58a19`, `#b65076`) from `workbench-ui.js`; those hues identify data series rather than application actions. Warning and error badges retain amber and red semantics.

## Typography

The system sans stack supports Chinese labels and technical numbers. It is interface typography, not a decorative display treatment. Page headings use the headline role; section headings use title; subheadings use a smaller semibold step (18px, 620). Body copy is restrained, with paragraph line height (1.65). Fields and hints generally use compact text (12–14px), with setting labels at (13px). Tabular numerals support statistics and tables; monospace supports paths, code and waveform readouts.

**The Reading Rule.** Keep technical labels and units adjacent to their values. Use type weight and spacing before adding ornament.

## Layout

Desktop uses a fixed left rail (216px), content inset (40px horizontally, 34px at the top), and a maximum main width (1850px). The configuration workspace pairs controls with circuit and budget context, separated by a section gap (24px). Primary controls form three columns; method parameters use compact grids inside disclosure groups.

The action bar stays at the bottom of configuration, with content clearance (115px). At (1200px) the rail narrows to (192px); at (1050px) primary fields move to two columns. At (760px), the rail becomes a sticky top navigation, the workspace becomes one column, and validation/run remain two adjacent buttons below their status text. Preserve the final cascade when extending these rules: earlier (950px) preview rules remain underneath the later composition overrides.

Comparison SVG scales with its container. Wide statistics tables scroll within their wrapper. Waveforms intentionally retain their own horizontal viewport to protect trace readability.

## Elevation & Depth

Cards are flat and outlined. Tonal surfaces, group headers and fine dividers carry hierarchy. Shadows are reserved for overlays, chart tooltips, primary-button hover and the persistent action bar; they do not lift every panel. The action bar uses a faint upward shadow (`0 -5px 20px #30276506`); tooltips use (`0 5px 22px #24233822`).

## Shapes

Controls are gently rounded; groups and navigation use the group radius, while cards use the card radius. Fine one-pixel boundaries and rectangular panel geometry suit the research desk. The chip logo uses an inline SVG outline rather than a glyph icon.

## Components

### Buttons

Primary buttons use violet with white text; secondary buttons use a white surface and neutral outline. Disabled controls lower opacity (.48). Focus is an offset outline (2px, offset 3px). Hover lifts enabled buttons (1px); press returns them and scales (.98). Transitions last (160ms). Preserve explicit text labels.

### Cards / Containers

White outlined cards group related content. Configuration groups have a pale header, compact interior padding (18px), and disclosure affordances. Per-method editors use tighter headings and grids. Checked method controls gain a tinted fill and border as well as colored text.

### Inputs / Fields

Fields use inherited sans typography, visible neutral boundaries and violet focus/caret treatments. Grouped configuration inputs retain a minimum height (36px), with compact padding (7px 10px). Pair controls keep related values together; advanced JSON remains a disclosed monospace editor.

### Navigation

Inline SVG icons accompany text. Active state uses the Selection Rule. Narrow navigation remains horizontally accessible; its icons sit above compact labels.

### Analytical SVG and evidence

The comparison chart pairs a toolbar, series toggles and hover readout with the original-statistics table. Single, mean and sample-SD modes retain their own explicit labels. Circuit arrays and waveform traces are drawn from the underlying materials. Keep exports and evidence actions adjacent to their visualization.

Page entry lasts (250ms); disclosed panels open over (220ms), with easing `cubic-bezier(.16,1,.3,1)`. Comparison graphs have no CSS entry fade. Reduced-motion preference disables animations and transitions.

## Do's and Don'ts

### Do:

- **Do** retain quiet surfaces and readable technical labels.
- **Do** keep validation and execution accessible while editing long forms.
- **Do** preserve visible warnings, missing estimates and evidence provenance.
- **Do** keep charts responsive and confine wide evidence to local scrolling.

### Don't:

- **Don't** reintroduce the superseded navy/cyan theme through legacy declarations.
- **Don't** turn categorical chart colors into extra interface accents.
- **Don't** replace real SVG circuit or evidence views with decorative mock data.

Not canonized: dormant legacy eyebrow styles and superseded theme values are implementation residue, not reusable design rules. System sans typography is retained for the Operate interface; it is not a decorative display-face prescription.
