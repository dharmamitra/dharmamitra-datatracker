# Dharmamitra data updates

A public log of changes to the text corpora behind [DharmaNexus](https://dharmamitra.org/nexus) and Dharmamitra:
Sanskrit, Tibetan, Chinese and Pali.

**Read it here: https://dharmamitra.github.io/dharmamitra-datatracker/**

The log covers:
- editions added;
- texts whose wording or segmentation was revised;
- texts removed;
- catalogue and metadata updates;
- machine-translation updates.

Activity is bundled per week (Monday to Sunday, UTC). Large updates get a short summary. An activity chart shows the weekly and monthly pulse. Its heights are logarithmic, so bulk metadata passes do not dominate the chart.

The machine-readable data is in [`data/updates.json`](data/updates.json).

## How it is built

`generate.py` reads the git history of the data repositories:
- [dharmanexus-sanskrit](https://github.com/dharmamitra/dharmanexus-sanskrit)
- [dharmanexus-chinese](https://github.com/dharmamitra/dharmanexus-chinese)
- [dharmanexus-pali](https://github.com/dharmamitra/dharmanexus-pali)
- dharmanexus-tibetan

From that history it writes `index.html` and `data/updates.json`.

```
python3 generate.py --repos-dir <dir with clones named dharmanexus-*>
```

Each week is compared with the end of the previous active week:
- **texts:** files in `segments/` that were added, removed or modified;
- **metadata:** changed fields of the catalogue (`*_files.json`) and of `metadata/`;
- **machine translations:** files in `translations/`.

For new texts, the bibliographic edition is taken from the catalogue entry.

**Updates run by themselves.** The GitHub Actions workflow `.github/workflows/update.yml` checks every 30 minutes whether a data repository has new commits; it also runs once a new week has begun. If either is the case, it regenerates the log and pushes it, and GitHub Pages republishes the page.

- Completed weeks are stored in `data/updates.json` and reused. Only the latest week is recomputed, so a run takes a few minutes.
- The private Tibetan repository is read with a read-only deploy key (repository secret `TIBETAN_DEPLOY_KEY`).
- A push that changes `notes/`, the generator or the workflow regenerates the page right away.
- To regenerate by hand, open **Actions → Update data log → Run workflow** and tick **force**.
- To rebuild the whole history locally: `python3 generate.py --full`.

To add a short summary to a week, write an HTML fragment to `notes/<YYYY-Www>.html`, e.g. `notes/2026-W48.html`.
