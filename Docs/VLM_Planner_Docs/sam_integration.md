# How I added SAM to the object detector

When I asked for the blue cube, Grounding DINO gave me a rectangle around it. I wanted the depth points on the cube itself. I used the rectangle as a prompt for [SAM 2.1 Small](https://huggingface.co/facebook/sam2.1-hiera-small).

```text
Grounding DINO or Florence-2 → box + RGB image
                                      ↓
                                SAM 2.1 Small
                                      ↓
                                 Object mask
                                      ↓
                     Depth + camera calibration + TF
                                      ↓
                        Object points in world (m)
```

I kept the colour check to help choose the right box. In [object_detector.py](../../classical/src/ur5e_robotiq_perception/scripts/object_detector.py) I project the masked depth pixels into 3D and filter out points near the tabletop. A mask can still include shadows or part of the gripper.

## How I checked it

I opened these panels in Foxglove **before** asking `Where is the blue cube?` in the planner.

| Topic | What I look for |
| --- | --- |
| `/object_detector/debug_image` | Detection box and cyan outline |
| `/object_detector/mask` | White pixels on the selected object |
| `/object_detector/object_cloud` | 3D points with the fixed frame set to `world` |

I got 729 mask pixels and 436 depth points for the blue cube in one run. The detector publishes on successful requests. If a request fails, I check the timestamp because the panel can still show the last result.