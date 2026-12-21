# PyAV and FFmpeg with VA-API (amd64 image)

Kiboto converts videos with PyAV (`av` in requirements.lock). The av wheel brings its own FFmpeg,
built without VA-API, so a film decoded on an Intel graphics chip can't be resized and encoded there
without copying every frame to the processor and back. With "Use the graphics chip" on (Video
settings, off by default), Kiboto keeps a film's frames on the chip from decoding to encoding
(backend/services/video_chip.py), and that needs FFmpeg built with VA-API.

So the amd64 image builds both from their source in the Dockerfile's `pyav-build` stage:

- `pin.env`: the FFmpeg and PyAV versions and the SHA-256 of their source archives. PyAV's version and
  hash are the ones requirements.lock pins (tests/test_gpuchip_image.py checks it), so the lock stays
  what is installed: the image installs the wheel from it, then puts the av package built here in its
  place in the same layer.
- `build.sh`: builds FFmpeg with the configure options of the PyAV wheel's own FFmpeg plus
  `--enable-vaapi` (the script says which options differ and why), then PyAV from its source against it
  with the patch below, and checks the result says it has VA-API and Quick Sync.
- `build-requirements.lock`: Cython and setuptools for PyAV's build, pinned with hashes; build stage only.
- `vendor.py`: puts the libraries FFmpeg is built with into `av.libs` under hashed names, as the wheel
  does, so a machine of its own needs no new packages. VA-API, libdrm and oneVPL stay the system's.
- `buffersrc-hw-frames.patch`: a change to the Cython sources in PyAV’s `generated/` folder. `Graph.add_buffer` hands the template frame's
  `hw_frames_ctx` to the buffer source (`av_buffersrc_parameters_set`) before it starts, so a filter
  such as `vpp_qsv` can take frames that are still on the chip. Without it PyAV's buffer source only
  knows the frame's size and format, and the graph can't be configured for chip frames. The change is
  offered upstream to PyAV; once a PyAV release has it, drop the patch and this note.

The arm64 image, the Companion app and a development machine keep the plain wheel: everything to do
with the graphics chip is probed when it is used and stays off where it isn't there.

Raising a version: change it and its SHA-256 in `pin.env` (PyAV together with requirements.lock),
check the patch still applies, and read the release notes. The image build's own check (VA-API and
Quick Sync in `hwdevices_available()`) and the hardware runner's chip check
(scripts/hardware_chip_check.py) say whether the result still works.
