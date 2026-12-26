# Changelog

The 3DFP API that this plugin uses is a paid, subscription-based add-on to a 3dfilamentprofiles.com account
(also included in some Patreon tiers). Without an API key the plugin can't do anything.

## 1.3.6 (2026-12-25)

**Uses far fewer API requests.**
- *Fill slots from 3DFP* keeps each spool's profile for 14 days instead of fetching all of them every time. Filling the same spools again
  takes 1 request instead of 1 plus 1 per spool. The first Fill for a printer and nozzle size still fetches them all.
- The check after slicing reloads the spool list when it's more than 12 hours old (was 1 hour), and not at all when fewer than 100
  requests are left this month.
- A print start still reads your spool list first, so the right spool is deducted.

If you change a spool's print settings in 3DFP, press *Use in slot* on that spool: that always fetches them again.

## 1.3.5 (2026-12-25)

**Update 3DFP AMS Sync too, if you use it and want it to set slot colours on the printer** (optional, new in its version of 2026-12-25).
A spool without an RFID tag then gets its material and colour set on the printer when you put it in an AMS slot in 3DFP. That needs LAN
Only Mode and Developer Mode on that printer, and Bambu Handy and cloud printing don't work for it then. Everything else in this release
works with the version you have. How: [Updating](https://github.com/macdat-git/3dfp-ams-sync#updating).

**Fill slots from 3DFP cleans up leftover slots.** OrcaSlicer's own AMS sync can add a new spool at the end of its list and leave the old slot
behind. Fill skipped that slot and said 3DFP had no spool for it. With 3DFP AMS Sync running, it's now set to *Empty*, and the result
says that you can delete it. It says the same for the slot of an empty AMS HT or external spool.

**Clearer help with wrong slot colours.** When a slot's colour doesn't match its spool, the result now says how to correct it: sync the
filaments from the AMS in OrcaSlicer and choose *Overwriting* in that window, not *Mapping*. *Mapping* pairs slots with spools by colour,
so a slot can keep its old one.

## 1.3.4 (2026-12-25)

**Update 3DFP AMS Sync too, if you use it.** Updating the plugin doesn't update this companion service, and the empty slots below need
its version of 2026-12-25 or newer. How: [Updating](https://github.com/macdat-git/3dfp-ams-sync#updating). Also new in the service since
2026-12-23:
- a Bambu Lab spool is recognized by the RFID tag on either side;
- a spool whose AMS slot you set in 3DFP yourself stays there, also when the printer has no filament set for that slot. It used to go to
  the *To Review* shelf.

**Empty slots say so.** With 3DFP AMS Sync the plugin knows which AMS positions are empty. The Slots tab shows such a slot as *Empty* and follows spools going in and out by itself.

**Fill slots from 3DFP takes spools that are gone off the list.** A slot whose AMS position is empty is set to a filament named
*Empty*, and one with a spool that nobody has identified, with no filament set on the printer, to *Unknown spool*. Their slot numbers
stay the same. Press *Fill slots from 3DFP* again once a spool is in. If a slice uses an Empty slot, the plugin warns you, and it
deducts nothing for that slot.

Without the service nothing changes: 3DFP can't tell an empty position from a spool it doesn't know, so the slot keeps what it had.

## 1.3.3 (2026-12-24)

**Fill slots from 3DFP puts each spool in its own slot.** It used to count along: first spool in slot 1, next one in slot 2, and
so on. When 3DFP had no spool for one AMS position, or OrcaSlicer had its slots in another order (filaments added later sit at the
end), the spools after it landed in the wrong slots and the last slot kept its old name. Now a spool goes to the slot with its
filament type, colour and name, and only the ones that match no slot are placed in AMS order.

**It tells you which slot it couldn't fill.** A slot without a spool in 3DFP keeps what it had, and the result starts with
that slot and the AMS position 3DFP has nothing for. A slot where OrcaSlicer doesn't take the new filament is tried a second time and
reported if that fails too.

If 1.3.2 or older filled slots wrongly, sync the filament list from the AMS in OrcaSlicer first, then press *Fill slots from 3DFP*.

## 1.3.2 (2026-12-23)

**"Bambu Lab" in full.** OrcaSlicer draws its Bambu logo in place of the word "Bambu" at the start of a slot's filament name, so
*Bambu Lab PLA Basic Red* showed as the logo and *Lab PLA Basic Red*. The plugin's presets now keep the whole name.

**No second colour block.** The presets no longer carry a colour, so a slot only shows its own colour, on the number. The setting
*Use the filament's colour* is gone, because it has nothing left to do.

Press *Fill slots from 3DFP* once to replace the presets from 1.3.1. The old Bambu Lab ones are removed from OrcaSlicer's list
when no slot uses them.

Also fixed: without any saved user preset and not signed in to Orca Cloud, the plugin could write its presets to a different user
folder than the one OrcaSlicer reads.

## 1.3.1 (2026-12-23)

**Slots show the real filament.** *Fill slots from 3DFP* and *Use in slot* set every slot to a Generic preset, because 3DFP
bases all its presets on Generic ones. Now each slot gets a preset with the filament's own brand, type and colour in its name,
such as *Bambu Lab PLA Basic Red* or *SUNLU PETG High Speed Matte Grey*. It builds on OrcaSlicer's preset for that filament when
your printer has one, and is ready at once, without a restart.

**3DFP's settings stay in every slot.** They were unsaved edits, and OrcaSlicer could drop them when the next slot was
filled. They are now part of the slot's preset.

**Spool links follow the preset's name.** A slot filled by the plugin is linked to the spool it was filled from, also when the
slot's colour is different. OrcaSlicer 2.5.4 doesn't let a plugin change slot colours, so the result of *Fill slots from 3DFP*
lists the ones you need to change.

## 1.3.0 (2026-12-23)

**A spool that runs out during a print.** When you replace it with another one (or AMS auto-refill switches to a backup), the
rest of the print is now deducted from the new spool. This needs the companion service, [3DFP AMS Sync](https://github.com/macdat-git/3dfp-ams-sync),
updated and running: the plugin works out how much each spool has used by the end of every layer, and the service sees on the
printer at which layer the spool changed. The change shows in History as *Spool replaced during a print*, with **Undo**.
Without the service nothing changes.

## 1.2.7 (2026-12-23)

**The slot picker keeps your choice.** In Spools, clicking the slot picker next to *Use in slot* redrew the list, so the
picker closed and stayed on slot 1. In Find, it went back to slot 1 when the filament's details arrived or another action
finished. Now it stays open while you choose, and each filament and spool keeps the slot you picked for it, also after
*Use in slot*. Thanks to the user who reported this on Orca Cloud.

## 1.2.6 (2026-12-22)

**Undo works after a spool ran out.** When a print emptied a spool, 3DFP moved it to *Empty*, and Undo tried to put it back
in its old place. If another spool was in that AMS slot by then, 3DFP refused the whole update and the grams weren't put
back either. Now the grams always go back; when the old place is taken, the spool goes to your Shelf and Undo says so.
Undo also works for spools that were on *Shelf*, which is how 3DFP shows a spool without a saved location.

**Undo can't add too much.** If a spool was already empty, 3DFP deducts 0 g. The history recorded the full amount, so an
undo would have added grams that were never taken off.

**The right message for too many requests.** 3DFP also allows at most 60 requests a minute. Going over that was reported as
the monthly quota being used up; now it says how long to wait.

**New printers.** Profiles for the Bambu Lab P3C and H3C.

**Location codes.** Undo uses 3DFP's new location codes, so it still works after you rename a location.

## 1.2.5 (2026-12-12)

**The right spool when two look alike.** With two spools of the same type and colour in one AMS (say, black SUNLU
PETG High Speed Matte in A-1 and black Bambu Lab PETG Basic in A-3), auto-link took the first AMS position, while
OrcaSlicer printed from the one whose filament matches the slot's preset. So a print with Bambu PETG Basic was deducted
from the SUNLU spool. Now, among spools of about the same colour, the one whose brand and finish appear in the slot's
preset name wins; the AMS position only decides a full tie. Colour still comes first: a yellow slot never gets a black
spool because the brand matches.

## 1.2.4 (2026-12-11)

**Support filament finds its spool.** Support filament such as Bambu Support For PLA/PETG has filament type PLA, so
auto-link took it for plain PLA and showed (and would deduct from) a black PLA spool. Now a support slot only matches
a spool that 3DFP lists as support, and a plain PLA slot never gets a support spool. The slice check warns when a slot
and its spool differ in this, for example a hand link from a support slot to a PLA Basic spool.

**Clearer Slots buttons, with help on hover.** The three buttons under the slot list are renamed, and hovering over one
explains what it does:
- **Reread Orca slots** (was *Refresh slots*): reads OrcaSlicer's filament slots again, without contacting 3DFP.
- **Fill slots from 3DFP** (was *Load my AMS*): sets the slots from the spools your 3DFP locations place in this printer.
- **Reset spool links** (was *Clear links*): removes the spools you picked for slots by hand, so auto-link picks them.

**Description.** The plugin description lists the features added since 1.2.0: slot positions, support filament matching,
stale hand links giving way to the AMS spool, help on hover, and the panel opening when OrcaSlicer starts.

## 1.2.3 (2026-12-04)

**The panel opens when OrcaSlicer starts.** It used to open only when a project was opened, so it stayed closed when
OrcaSlicer started with an empty project. Now it opens as soon as OrcaSlicer is ready. **Open this panel** in Settings
still turns that off.

## 1.2.2 (2026-11-27)

**Old slot links no longer deduct from the wrong spool.** With auto-link on, a slot linked by hand to a spool that 3DFP
has somewhere other than this printer (on a shelf, in the other printer) uses the matching spool in the printer's AMS
instead, because the linked spool was swapped out. The slice check says which spool is used and where the old one is. If
no AMS spool matches the slot, the hand link is still used. Before, a stale link to a spool on a shelf was deducted even
though the right spool was in the AMS.

## 1.2.1 (2026-11-27)

**Slot names.** Slots are shown with their position as named in your 3DFP locations, e.g. `Slot 1 (AMS: A-2)` or
`Slot 3 (AMS: HT-A-1)`, in the Slots list, the **Use in slot** picker, *Last slice* and the slice-check warnings. The position
comes from the spool linked to the slot, or the one auto-link would pick (marked *auto*). A slot linked by hand to a spool
that 3DFP has outside this printer shows that spool's location, such as `Shelf: To Review`, in the warning colour.

**Links no longer copy between slots.** With auto-link on, a slot is no longer linked to a spool just because it uses a
filament preset that was linked to that spool before. That linked the same spool to every slot using that preset, and
those links overrode auto-link. Without auto-link it works as before.

**Clear links** (Slots) removes all the spools you picked for slots by hand, so auto-link picks each slot's spool from
3DFP's AMS locations. Press it twice to confirm.

## 1.2.0 (2026-11-27)

**Slice checks.** After each slice, the plugin checks the spool each used slot would be deducted from. It warns, in a
notification and under *Last slice* in Slots, when:
- the spool doesn't have enough filament for the print plus a spare margin (**Spare filament**, 10 g by default). A spool
  used by several slots is checked against their total;
- the spool's material doesn't match the slot's filament type, or its colour is clearly different;
- a slot you linked by hand has a spool that 3DFP has somewhere other than this printer (a sign it was swapped);
- a linked spool is no longer in your 3DFP spools.

The warnings update when you change a link in Slots. They use the spool list the plugin already has, and reload it (one
request) only when it's more than an hour old. Turn them off with **Check each slice against your spools** in Settings.

**Load my AMS** (Slots): sets OrcaSlicer's filament slots from the spools 3DFP has in the selected printer, in AMS order
(AMS HT and external spools last). Each slot gets that spool's 3DFP preset and colour. It asks you to confirm first, and
says how many filament slots to add when the AMS has more spools than OrcaSlicer has slots. With auto-link on, manual links
on the loaded slots are removed so they can't go stale.

**History tab and Undo.** Every deduction, spool marked empty and undo is listed, newest first. **Undo** (in History, and
**Undo last deduction** in Slots) adds the grams back to the spool's current 3DFP weight, so later deductions stay. A
spool that 3DFP moved to *Empty* goes back to its previous location. Undoing the last slice's deduction lets you deduct it
again, e.g. after linking the right spool. Deductions logged by earlier versions are imported from `events.log`.

**Spools tab** (renamed from *My spools*):
- **Mark empty** on an opened spool sets it to 0 g; 3DFP then applies your empty-spool setting. Press it twice to confirm.
- **low stock** filter: spools under the **Low stock below** weight (150 g by default), lowest first.
- **Totals**: filament left per material, with a *low* tag on materials under the low stock weight.

**API quota.** Settings shows the requests left this month and when that was last seen, also after a restart. You get one
warning a month when fewer than 100 are left. The quota is per account, so it includes other tools that use your key.

**Description.** The plugin description and README now say that the 3DFP API is a paid subscription add-on.

## 1.1.2 (2026-11-26)

- New setting **Add new RFID spools to 3DFP**, shown only while the [3DFP AMS Sync](https://github.com/macdat-git/3dfp-ams-sync)
  service runs on the same PC (it leaves `ams_sync.json` in the plugin's data folder). It turns the service's adding of new
  Bambu RFID spools on or off; on by default.
- The README has a *3DFP AMS Sync* section on getting the service from GitHub, and the **Link slots to spools automatically**
  hint links to it.

## 1.1.1 (2026-11-25)

- **Deduct without asking** is on by default: filament is taken off the slots' 3DFP spools as soon as a print is sent, and
  the result shows as a notification. Turn it off to get a notification with a **Deduct** link instead.

## 1.1.0 (2026-11-25)

- **Link slots to spools automatically**: a used slot with no spool picked in Slots gets the spool that 3DFP places in the
  selected printer's AMS (same filament type, then closest colour, then AMS order). The spool list is re-read when the
  print starts. Slots that can't be matched raise a warning notification.
- Slices, print starts, links and deductions are written to `events.log` in the plugin's data folder.

## 1.0.3 (2026-11-23)

- Updated user presets stay in step with Orca Cloud sync: the preset's `.info` file is updated so a changed preset is
  uploaded, and a leftover `.info` no longer gets a new preset deleted.

## 1.0.2 (2026-11-23)

- The spool logo is the plugin's icon and panel logo.

## 1.0.1 (2026-11-23)

- First release: a docked panel to search the 3DFP catalog and your spools, apply a 3DFP OrcaSlicer preset to a filament
  slot and save it as a user preset, and deduct the grams a slice used from linked 3DFP spools.
