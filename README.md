# Blender-render

Parallel GitHub Actions renderer for YouTube Shorts. Push a packed `.blend` into `jobs/`, then dispatch `.github/workflows/render-blend.yml`. Up to 20 Ubuntu runners split `start_frame..end_frame`, write PNG frames, and stitch one MP4 with `ffmpeg`.

## Add a packed scene

1. In Blender: **File → External Data → Pack Resources**, then save.
2. Copy the file to `jobs/`, for example `jobs/scene.blend`.
3. If the file is large, use Git LFS (already configured for `*.blend`):

```bash
git lfs install
git add .gitattributes jobs/scene.blend
git commit -m "Add packed Shorts scene"
git push origin main
```

Files under GitHub's 100 MB limit can also be committed without LFS. The workflow checks out LFS objects and rejects leftover LFS pointer files.

## Trigger a render

The workflow must be on the default branch (`main`) before `workflow_dispatch` works.

**GitHub UI:** Actions → Parallel Blender Render → Run workflow.

**API:**

```bash
gh workflow run render-blend.yml \
  --ref main \
  -f blend_file=jobs/scene.blend \
  -f start_frame=1 \
  -f end_frame=1200 \
  -f fps=30 \
  -f samples=0 \
  -f shards=16 \
  -f blender_version=5.3.1 \
  -f output_name=render
```

```bash
curl -X POST \
  -H "Accept: application/vnd.github+json" \
  -H "Authorization: Bearer $GITHUB_TOKEN" \
  https://api.github.com/repos/footfugusamogus-cmd/Blender-render/actions/workflows/render-blend.yml/dispatches \
  -d '{"ref":"main","inputs":{"blend_file":"jobs/scene.blend","start_frame":"1","end_frame":"1200","fps":"30","samples":"0","shards":"16","blender_version":"5.3.1","output_name":"render"}}'
```

### `workflow_dispatch` inputs

| Input | Required | Default | Notes |
| --- | --- | --- | --- |
| `blend_file` | yes | | Path under `jobs/`, e.g. `jobs/scene.blend` |
| `start_frame` | yes | `1` | First frame |
| `end_frame` | yes | `1200` | Last frame |
| `fps` | no | `30` | MP4 frame rate |
| `samples` | no | `0` | Cycles samples; `0` keeps the `.blend` setting |
| `shards` | no | `16` | Parallel Ubuntu runners, 1–20 |
| `blender_version` | no | `5.3.1` | `5.3.1` or `4.2.3` |
| `output_name` | no | `render` | Artifact MP4 stem |

Download the `*-mp4` artifact from the finished run. Default 1200 frames at 30 FPS is a 40-second Short; set the camera to 1080×1920 in the `.blend`.

## Validate locally

```bash
python3 scripts/validate_blend_inputs.py --workflow .github/workflows/render-blend.yml
python3 scripts/validate_blend_inputs.py \
  --blend-file jobs/scene.blend \
  --start-frame 1 --end-frame 1200 \
  --fps 30 --samples 0 --shards 16 \
  --blender-version 5.3.1 --output-name render \
  --check-file
```
