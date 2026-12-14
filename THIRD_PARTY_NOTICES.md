The Windows distribution modifies rapidocr-onnxruntime 1.2.3 utils.py at
build time to load the supplied models with OpenCV DNN. Recognition labels
come from the original recognition model metadata. The package's original
license and attribution are retained in the distribution.

The replay codec uses python-zstandard 0.24.0. The runtime includes the
upstream wheel's license and metadata under zstandard-0.24.0.dist-info.

# Format references

The terrain decoder follows the TRB/RLE format documented in
https://github.com/landaire/wows-toolkit/blob/main/crates/wowsunpack/src/models/terrain.rs
(consulted 2026-12-03). GameParams container decoding also references
https://github.com/landaire/wows-toolkit/blob/main/crates/wowsunpack/src/game_params/convert/mod.rs
The references are MIT licensed:

The armor-stream parser in `wows_autopilot/armor_geometry.py` also adapts
`crates/wowsunpack/src/models/geometry.rs` at commit
`31d011a5f1449a6bc3d7badbd72509bfd1516da4` of the same project. Its format
reference is covered by the Lander Brandt MIT notice below. The local extraction
retains individual material/layer keys instead of aggregating their thicknesses.

Copyright 2026 Lander Brandt

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the “Software”), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED “AS IS”, WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

Extracted World of Warships assets remain the property of their respective owners. They are local development inputs, not a redistribution package.

The atmospheric/drag equations in `wows_autopilot/ballistics.py` reference
WoWs-Builder-Team's `BallisticHelper.cs` at commit
538e63027a55f0d08212d985e62220043f44fe61 and Lander Brandt's ballistics notes:
https://github.com/landaire/wows-toolkit/blob/main/docs/BALLISTICS.md
The corresponding MIT notices are retained in this file. Integration and
interception code are local adaptations; no claim is made that time compression
or terrain collision behavior has been fully validated against the live game.

## ShipBuilder propulsion formulas

The longitudinal propulsion implementation in wows_autopilot/propulsion.py is adapted from WoWs-Builder-Team/WoWs-ShipBuilder, commit 538e63027a55f0d08212d985e62220043f44fe61, src/WoWsShipBuilder.Common/Features/DataContainers/AccelerationCalculator.cs and Constants.cs.

Active speed-boost stacking also follows Features/DataContainers/Ship/ManeuverabilityDataContainer.cs at the same commit: speed bonuses are additive to the ordinary speed multiplier, while nonzero boost propulsion values override the corresponding ordinary acceleration parameters.

https://github.com/WoWs-Builder-Team/WoWs-ShipBuilder

MIT License

Copyright (c) 2021 WoWs-Builder-Team

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

