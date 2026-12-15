# MCW design system

The look of the MCW web app (Django templates, vanilla CSS). Source of truth for colours and
components: `static/css/skin.css` (loaded last), on top of `tokens.css`, `app.css` and `theme.css`.
Structure follows the DESIGN.md format from VoltAgent/awesome-design-md.

## Overview

An internal factory workflow app used on phones on the shop floor and on desktops in offices.
Persian, right to left, Jalali dates, Persian digits. Calm lapis surfaces with one warm accent
(gold). Light theme only: the app never switches to dark by itself.

## Colors

### Brand and accent
- Ink `#14204A`: header, hero, dark buttons, the "+" button, main text.
- Lapis `#2B3FA0`: primary buttons (white text), links, focus ring.
- Gold `#C79A3B`: the current place (active nav dot, selected chips). Never a status.
- Gold soft `#F3E3BC`: icon tiles. Gold wash `#FBF5E8`: hover and drag states.

### Surface
- Page `#F5F6FA`, card `#FFFFFF`, soft `#E3E7F6` / `#EEF1F8`.

### Borders
- Line `#DDE2EE`.

### Text
- Main `#14204A`, muted `#5B6478` (`#4A5470` on soft surfaces).

### Semantic (always colour + icon + word)
- Success `#16A34A` / text `#15803D` / bg `#DCFCE7`.
- Warning text `#B45309` / bg `#FEF3C7`.
- Error `#DC2626` (button, white text) / text `#B91C1C` / bg `#FEE2E2` / border `#FECACA`.

### Scrim
- `rgb(20 32 74 / .4–.45)` behind sheets (quick request, date sheet on phones).

## Typography
- Vazirmatn 400/500/700, vendored in `static/fonts`. Base 16px, line height 1.6, minimum 12px.
- Headings bold, `text-wrap: balance`; numbers in badges and meta use tabular figures.

## Layout
- Phone first. One column under 720px, bottom pill bar; side rail from 1024px.
- Spacing steps 4/8/12/16/24/32. Content keeps clear of the bottom bar and the safe area.

## Elevation
- Cards: radius 28 (sections) / 22 (rows) / 18 (small), hairline border plus a soft lifted shadow.
- Sheets and popovers: radius 24–32 with a deeper shadow.

## Components
- **Bottom bar**: white pill; order (right to left) خانه، کارها، +، پیام‌ها، پروفایل. The "+" is a
  60px ink circle and opens the quick request sheet (`/quick/`, `data-kh-quick`).
- **Icons**: Remix Icon filled (`core/icons.py`), navy on a 44–48px gold-soft tile; the incident
  button is white on red.
- **Cards**: white, radius 28, gentle rise on first paint, icon tile turns ink on hover.
- **Buttons**: lapis primary, ink pill, ghost; at least 44px tall (56px main worker buttons).
- **Date field**: calendar icon + chevron; Jalali popover with month and year lists; on phones a
  bottom sheet. Time inputs only where a time is needed (`.kh-timepair` for from/to).
- **People picker**: chips (`kh-pick.js`); every search keeps earlier picks.
- **Upload**: one row with file-type tile, name, state and size, turning lapis-gold border,
  progress line while sending (`kh-upload.js`).
- **Code entry**: one cell per digit, paste, error shake, auto send, recovery-code fallback
  (`kh-otp.js`).
- **Loading**: shimmer skeletons (`.kh-skel`), busy htmx targets dim and shimmer.
- **Notifications and toasts**: white card, round status icon, title, word · section · time,
  X marks read (never deletes). Empty state «همه را دیده‌اید».

## Responsive behavior
- Checked at 320, 390 and 1280 px: no horizontal scroll, touch targets ≥ 44px.
- Reduced motion turns off rises, shimmers, the turning border and the login map animation.
