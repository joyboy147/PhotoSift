# Desktop and CLI reference

## Protect people first

Open **Choose people to protect** and check the saved people you want to
protect for this session. Your selection applies to all folders you scan
until you change it or close PhotoSift.

Use **Add reference photos** to choose a folder, then select **Find people**.
**Protect selected** saves a new person. **Add to saved person** lets you
confirm that the detected faces belong to someone already saved. PhotoSift
can suggest a match when it finds a clear one. Cleanup scans never add
examples automatically. Use **Remove saved person** in the picker to remove
their saved protection, or uncheck them to leave them out of this session. Use **Rename** to change a
saved label. Under **More options → Merge saved people**, compare the face
examples and choose which profile and name to keep.

## Scan and review photos

Choose **Continue to scan**, add one or more folders, and select **Analyze
photos**. Results appear in a list as the scan runs. Use **Show photos** to
switch to thumbnails. **Select all filtered** includes results across thumbnail pages.

Use **Add folder** and **Remove** to choose which folders to scan. Under **Scan
options**, **Flag shared graphics** suggests removal for images that look like
memes or quote cards. **Extra exact copies** suggests removal for redundant
identical files. Both options apply across all folders.

**Text cleanup** applies to every folder in the scan, including subfolders.
It starts off. Turn it on to suggest removal for clear text-heavy images,
which can include documents. Strong text layouts can qualify when every
detected face is very small. In difficult lighting, stronger text evidence
and no detected faces are required. Protected-person matches stay protected.
Choose **Analyze photos** to apply a change.

**More options → Show memes and quotes** shows images in Review that look like forwarded
graphics. Check the group before applying a batch decision.

Under **Settings → Show advanced settings → Classification rules**, **Include graphics with small faces**
lets strong text-heavy graphics qualify for Deletion even when they contain a
small face. Leave **Flag shared graphics** on to use it.
Confident protected-person matches are kept out of Deletion in this mode.

## Organize safely

Copy files into `safe`, `review`, and `delete` folders inside each
source folder or choose a separate destination under **Advanced options**.
PhotoSift keeps existing folders with those names if they already contain
files and creates numbered output folders as needed. New output folders are
excluded from parent-folder cleanup scans. Older output folders may be
included because earlier versions did not mark them.
Multiple source folders require a separate destination. You can
optionally create Photo-like, Document-like, Forwarded graphics, and Uncertain
subfolders or switch from Copy to Move under **Advanced options**.
**Suggested removal** is PhotoSift's recommendation. **Mark for removal** records your decision.
Choose a source folder in **Organize** before reviewing a Recycle Bin plan.
Each plan covers one folder and requires a fresh safety audit and a typed
confirmation.

Choose **Continue to organize**, then **Preview sorting plan**. The plan shows which files are sorted by your decisions and which use PhotoSift recommendations. Copying keeps the originals in place.

## Processing mode

Standard packages run on CPU. For optional NVIDIA acceleration, see the [CUDA guide](optional-cuda.md). Use `uv run photosift doctor` to check which modes are available.
**Settings → Show advanced settings** has processing overrides, face detection
thresholds, and the path to the desktop database. The desktop uses a stable
per-user location. When upgrading, launch PhotoSift once from the folder
containing your earlier `photosift.sqlite3`. If the new database does not
exist, PhotoSift copies your saved data and keeps the original in place.
If you already launched from a different folder, set `PHOTOSIFT_DATABASE` to
the absolute path of your earlier database before launching the app to keep
using it. To use desktop decisions from the CLI, pass the path shown in
Settings via `--database`.

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl+1`, `Ctrl+2`, `Ctrl+3` | Switch between Protect people, Scan and review, and Organize |
| `Ctrl+O` | Choose the current step's folder |
| `Ctrl+Enter` | Find people or analyze photos |
| `Ctrl+A` | Select all filtered results or all detected face groups |
| `Alt+I`, `Alt+R`, `Alt+D` | Keep, Send to Review, or Mark for removal |
| `Esc` | Cancel an active scan or close the active dialog |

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

## Protected people and match strictness

**Protected people...** on the first tab lists everyone saved by any earlier
search, with face examples, and lets you stop protecting someone. If relatives
are matched as a protected person, check those examples first, then raise
**Settings > Advanced > Match strictness** (default 0.45) and analyze again.
A higher value can also miss real matches, and those photos go to Review.
Strictness applies to the current session only.
