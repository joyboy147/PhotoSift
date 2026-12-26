# Desktop and CLI reference

## People

Choose a reference folder, select **Find people**, then protect the groups you recognize. Cleanup requires at least one protected person. Use **Merge selected** only when groups show the same person.

## Review classifications

Add folders and select **Analyze photos**. Check the reasons behind the classifications and mark your decisions. Use the visual-type filter and **Select all visible** for bulk decisions after checking the items. A visual type is an estimate.

Use **Add folder** and **Remove** to choose which folders to scan. Global
classification rules are under **Settings → Show advanced settings**.

When adding a folder, open **Scan options** to enable **Text cleanup** for
that folder and its subfolders. It starts off for each new folder. When on,
clear text-heavy images with no detected face can be classified as Deletion.
In difficult lighting, this requires stronger text evidence. The Review details
explain when a detected face or weaker text evidence kept an image in Review.
The folder list shows **Text cleanup: On**. Select a folder and use
**Scan options** to change it before the next scan.
Enable this only for folders where you are comfortable reviewing text-heavy
images in the Deletion category. Protected-person matches stay protected.

**Review likely forwards** shows images in Review that look like forwarded
graphics. Check the group before applying a batch decision.

Under **Settings → Show advanced settings → Classification rules**, **Clean forwarded clutter**
lets strong text-heavy graphics qualify for Deletion even when they contain a
small face. Leave **Classify text-heavy graphics as Deletion** on to use it.
Confident protected-person matches are kept out of Deletion in this mode.

## Organize safely

Copy files into `safe`, `review`, and `delete` folders inside each
source folder or choose a separate destination under **Advanced options**.
Multiple source folders require a separate destination. You can
optionally create Photo-like, Document-like, Forwarded graphics, and Uncertain
subfolders or switch from Copy to Move under **Advanced options**.
`Deletion` is an app classification and **Delete** records your decision.
Choose a source folder in **Organize** before reviewing a Recycle Bin plan.
Each plan covers one folder and requires a fresh safety audit and a typed
confirmation.

Copying starts when you confirm it in **Organize**.

## Processing mode

Standard packages run on CPU. For optional NVIDIA acceleration, see the [CUDA guide](optional-cuda.md). Use `uv run photosift doctor` to check which modes are available.
**Settings → Show advanced settings** has processing overrides, face detection
thresholds, and the read-only path to the local database. The CLI accepts a
custom path via `--database`.

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl+1`, `Ctrl+2`, `Ctrl+3` | Switch between People, Review, and Organize |
| `Ctrl+O` | Choose the current step's folder |
| `Ctrl+Enter` | Find people or analyze photos |
| `Ctrl+A` | Select all visible rows |
| `Alt+I`, `Alt+R`, `Alt+D` | Keep, Review later, or Mark for deletion |
| `Esc` | Close the active dialog |

There is intentionally no keyboard shortcut that performs a file operation.

## CLI examples

The GUI is the recommended starting point, but every analysis workflow is also
available from the command line:

```bash
# Inspect the local runtime and models
uv run photosift doctor

# Scan a folder without modifying it
uv run photosift scan /path/to/photos

# Enrol reference photos and inspect detected groups
uv run photosift enroll /path/to/reference-folder
uv run photosift clusters list

# Protect one person, or merge groups representing the same person
uv run photosift clusters protect person-001 --label "Family member"
uv run photosift clusters protect person-002 person-006 --label "Same person"

# Generate cleanup recommendations
uv run photosift cleanup /path/to/photos

# Preview the deletion safety audit; this does not delete anything
uv run photosift deletion-plan /path/to/photos

# Measure bounded local scan throughput without modifying files
uv run photosift benchmark /path/to/photos --workers 4 --iterations 3
```

Pass `--database /path/to/photosift.sqlite3` to use a custom local database and
`--json` where supported for machine-readable output. Run
`uv run photosift --help` for the complete command reference.
