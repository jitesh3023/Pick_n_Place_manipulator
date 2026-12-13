#!/usr/bin/env python3
"""Expand the Module 1 xacro into a plain URDF that Isaac Sim's URDF importer can read.

Isaac is started with the ROS package paths cleared (see VLA/scripts/start-isaac.sh),
so package:// mesh URIs are rewritten to absolute file paths.

PhysX mimic joints need finite limits, but the Robotiq 2F-85 description declares
four of its mimic finger joints as `continuous`. Those are converted to `revolute`
with limits derived from the joint they mimic.
"""
import argparse
import os
import re
import subprocess
import xml.etree.ElementTree as ET

from ament_index_python.packages import get_package_share_directory


def limit_continuous_mimic_joints(robot):
    joints = {j.get("name"): j for j in robot.findall("joint")}
    fixed = []
    for joint in joints.values():
        mimic = joint.find("mimic")
        if mimic is None or joint.get("type") != "continuous":
            continue
        source_limit = joints[mimic.get("joint")].find("limit")
        multiplier = float(mimic.get("multiplier", 1.0))
        offset = float(mimic.get("offset", 0.0))
        ends = [multiplier * float(source_limit.get(k)) + offset for k in ("lower", "upper")]
        joint.set("type", "revolute")
        ET.SubElement(joint, "limit", lower=f"{min(ends):g}", upper=f"{max(ends):g}",
                      velocity=source_limit.get("velocity"), effort=source_limit.get("effort"))
        fixed.append(joint.get("name"))
    return fixed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-o", "--output", default="/mnt/moveit/classical/isaac/ur5e_robotiq_isaac.urdf")
    args = parser.parse_args()

    xacro_file = os.path.join(get_package_share_directory("ur5e_robotiq_description"),
                              "urdf", "ur5e_robotiq.urdf.xacro")
    urdf = subprocess.run(["xacro", xacro_file], check=True, capture_output=True, text=True).stdout
    urdf = re.sub(r"package://([^/]+)/",
                  lambda m: get_package_share_directory(m.group(1)) + "/", urdf)

    robot = ET.fromstring(urdf)
    for name in limit_continuous_mimic_joints(robot):
        print(f"Added limits to mimic joint {name}")
    ET.indent(robot)

    out = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    ET.ElementTree(robot).write(out, encoding="utf-8", xml_declaration=True)
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
