#!/usr/bin/env python3
"""Fails a repository that types a Dictionary's key as an object that can be freed.

    scripts/check-freed-keys.py <project-dir>      # files from git ls-files

Godot checks every key it takes from or is given for a typed dictionary, and a freed object fails that
check. In 4.7.2 a loop over `Dictionary[SomeNode, V]` reaching a freed key, `has`/`get`/`erase`/`[]` with one,
and `duplicate()` of a dictionary holding one log an error in a debug build and crash (SIGSEGV) in a release
export. The same dictionary untyped is fine, as are `.keys()` and `.values()`.

Not covered: a freed object handed to a typed array (`has`, `find`, `count`, `erase`, `append`, `a[i] =`, `assign`
from an untyped array) or stored as a typed value crashes a release build the same way. Looping over those
is safe, so the type alone says nothing; test is_instance_valid first.

Flags, in tracked .gd files outside examples/ and tests/, `Dictionary[K, V]` where K is a Node, an
Object, or a script class that extends one. The classes come from the project's own scripts and the
addons linked under addons/; a K that cannot be resolved is not flagged. RefCounted and Resource keys
are held by the dictionary, so they pass. Leave the dictionary untyped, or key it by instance id.
A line that must keep one says `freed-key: allow <reason>` in a comment.
"""
import os
import re
import subprocess
import sys

DECL = re.compile(r"\bDictionary\[\s*([A-Za-z_][\w.]*)\s*,")
CLASS_NAME = re.compile(r"^(?:@\w+\s+)*class_name\s+(\w+)", re.M)
EXTENDS = re.compile(r"^(?:@\w+\s+)*(?:class_name\s+\w+\s+)?extends\s+(\"[^\"]+\"|[\w.]+)", re.M)
INNER = re.compile(r"^\s*class\s+(\w+)(?:\s+extends\s+(\"[^\"]+\"|[\w.]+))?\s*:", re.M)
ALIAS = re.compile(r"^const\s+(\w+)\s*(?::\s*\w+\s*)?:?=\s*preload\(\s*[\"']([^\"']+)[\"']\s*\)", re.M)
ALLOW = "freed-key: allow"
SKIP_DIRS = {".git", ".godot", ".deps", "build", "node_modules"}

# Every engine class (4.7) that is an Object and not RefCounted: ClassDB, less the RefCounted branch.
FREEABLE = frozenset("""
AcceptDialog AccessibilityServer AimModifier3D AnimatableBody2D AnimatableBody3D AnimatedSprite2D AnimatedSprite3D
AnimationMixer AnimationPlayer AnimationTree Area2D Area3D AreaLight3D AspectRatioContainer AudioListener2D
AudioListener3D AudioServer AudioStreamPlayer AudioStreamPlayer2D AudioStreamPlayer3D BackBufferCopy BaseButton
Bone2D BoneAttachment3D BoneConstraint3D BoneTwistDisperser3D BoxContainer Button CCDIK3D CPUParticles2D
CPUParticles3D CSGBox3D CSGCombiner3D CSGCylinder3D CSGMesh3D CSGPolygon3D CSGPrimitive3D CSGShape3D CSGSphere3D
CSGTorus3D Camera2D Camera3D CameraServer CanvasGroup CanvasItem CanvasLayer CanvasModulate CenterContainer
ChainIK3D CharacterBody2D CharacterBody3D CheckBox CheckButton ClassDB CodeEdit CollisionObject2D CollisionObject3D
CollisionPolygon2D CollisionPolygon3D CollisionShape2D CollisionShape3D ColorPicker ColorPickerButton ColorRect
ConeTwistJoint3D ConfirmationDialog Container Control ConvertTransformModifier3D CopyTransformModifier3D
DampedSpringJoint2D Decal DirectionalLight2D DirectionalLight3D DisplayServer EditorCommandPalette EditorDock
EditorFileDialog EditorFileSystem EditorFileSystemDirectory EditorInspector EditorInterface EditorPaths
EditorPlugin EditorProperty EditorResourcePicker EditorResourcePreview EditorScriptPicker EditorSelection
EditorSpinSlider EditorToaster EditorUndoRedoManager EditorVCSInterface Engine EngineDebugger FABRIK3D FileDialog
FileSystemDock FlowContainer FogVolume FoldableContainer FramebufferCacheRD GDExtensionManager
GDScriptLanguageProtocol GPUParticles2D GPUParticles3D GPUParticlesAttractor3D GPUParticlesAttractorBox3D
GPUParticlesAttractorSphere3D GPUParticlesAttractorVectorField3D GPUParticlesCollision3D GPUParticlesCollisionBox3D
GPUParticlesCollisionHeightField3D GPUParticlesCollisionSDF3D GPUParticlesCollisionSphere3D Generic6DOFJoint3D
Geometry2D Geometry3D GeometryInstance3D GodotInstance GraphEdit GraphElement GraphFrame GraphNode GridContainer
GridMap GridMapEditorPlugin GrooveJoint2D HBoxContainer HFlowContainer HScrollBar HSeparator HSlider
HSplitContainer HTTPRequest HingeJoint3D IKModifier3D IP ImporterMeshInstance3D Input InputMap InstancePlaceholder
ItemList IterateIK3D JNISingleton JSONRPC JacobianIK3D JavaClassWrapper JavaScriptBridge Joint2D Joint3D Label
Label3D Light2D Light3D LightOccluder2D LightmapGI LightmapProbe LimitAngularVelocityModifier3D Line2D LineEdit
LinkButton LookAtModifier3D MainLoop MarginContainer Marker2D Marker3D Marshalls MenuBar MenuButton MeshInstance2D
MeshInstance3D MissingNode ModifierBoneTarget3D MovieWriter MultiMeshInstance2D MultiMeshInstance3D
MultiplayerSpawner MultiplayerSynchronizer NativeMenu NavigationAgent2D NavigationAgent3D NavigationLink2D
NavigationLink3D NavigationMeshGenerator NavigationObstacle2D NavigationObstacle3D NavigationRegion2D
NavigationRegion3D NavigationServer2D NavigationServer2DManager NavigationServer3D NavigationServer3DManager
NinePatchRect Node Node2D Node3D OS Object OccluderInstance3D OmniLight3D OpenXRAndroidThreadSettingsExtension
OpenXRBindingModifierEditor OpenXRCompositionLayer OpenXRCompositionLayerCylinder OpenXRCompositionLayerEquirect
OpenXRCompositionLayerQuad OpenXRExtensionWrapper OpenXRExtensionWrapperExtension OpenXRFrameSynthesisExtension
OpenXRFutureExtension OpenXRHand OpenXRInteractionProfileEditor OpenXRInteractionProfileEditorBase
OpenXRInteractionProfileMetadata OpenXRRenderModel OpenXRRenderModelExtension OpenXRRenderModelManager
OpenXRSpatialAnchorCapability OpenXRSpatialEntityExtension OpenXRSpatialMarkerTrackingCapability
OpenXRSpatialPlaneTrackingCapability OpenXRVisibilityMask OptionButton Panel PanelContainer Parallax2D
ParallaxBackground ParallaxLayer Path2D Path3D PathFollow2D PathFollow3D Performance PhysicalBone2D PhysicalBone3D
PhysicalBoneSimulator3D PhysicsBody2D PhysicsBody3D PhysicsDirectBodyState2D PhysicsDirectBodyState2DExtension
PhysicsDirectBodyState3D PhysicsDirectBodyState3DExtension PhysicsDirectSpaceState2D
PhysicsDirectSpaceState2DExtension PhysicsDirectSpaceState3D PhysicsDirectSpaceState3DExtension PhysicsServer2D
PhysicsServer2DExtension PhysicsServer2DManager PhysicsServer3D PhysicsServer3DExtension PhysicsServer3DManager
PhysicsServer3DRenderingServerHandler PinJoint2D PinJoint3D PointLight2D Polygon2D Popup PopupMenu PopupPanel
ProgressBar ProjectSettings Range RayCast2D RayCast3D ReferenceRect ReflectionProbe RemoteTransform2D
RemoteTransform3D RenderData RenderDataExtension RenderDataRD RenderSceneData RenderSceneDataExtension
RenderSceneDataRD RenderingDevice RenderingServer ResourceLoader ResourcePreloader ResourceSaver ResourceUID
RetargetModifier3D RichTextLabel RigidBody2D RigidBody3D RootMotionView SceneTree ScriptCreateDialog ScriptEditor
ScriptEditorBase ScriptLanguage ScriptLanguageExtension ScrollBar ScrollContainer Separator ShaderGlobalsOverride
ShaderIncludeDB ShapeCast2D ShapeCast3D Skeleton2D Skeleton3D SkeletonIK3D SkeletonModifier3D Slider SliderJoint3D
SoftBody3D SpinBox SplineIK3D SplitContainer SpotLight3D SpringArm3D SpringBoneCollision3D
SpringBoneCollisionCapsule3D SpringBoneCollisionPlane3D SpringBoneCollisionSphere3D SpringBoneSimulator3D Sprite2D
Sprite3D SpriteBase3D StaticBody2D StaticBody3D StatusIndicator SubViewport SubViewportContainer TabBar
TabContainer TextEdit TextServerManager TextureButton TextureProgressBar TextureRect ThemeDB TileData TileMap
TileMapLayer Time Timer TouchScreenButton TranslationServer Tree TreeItem TwoBoneIK3D UndoRedo UniformSetCacheRD
VBoxContainer VFlowContainer VScrollBar VSeparator VSlider VSplitContainer VehicleBody3D VehicleWheel3D
VideoStreamPlayer Viewport VirtualJoystick VisibleOnScreenEnabler2D VisibleOnScreenEnabler3D
VisibleOnScreenNotifier2D VisibleOnScreenNotifier3D VisualInstance3D VoxelGI Window WorkerThreadPool
WorldEnvironment XRAnchor3D XRBodyModifier3D XRCamera3D XRController3D XRFaceModifier3D XRHandModifier3D XRNode3D
XROrigin3D XRServer XRVRS
""".split())


def code_part(line):
    # A '#' inside a string is rare enough here that cutting at the first one is the honest approximation.
    i = line.find("#")
    return line if i < 0 else line[:i]


class Classes:
    """Where every script class of the project comes from, by name and by path."""

    def __init__(self):
        self.by_name = {}
        self.by_path = {}

    def add(self, path, text):
        base = EXTENDS.search(text)
        entry = {
            "path": path,
            "base": base.group(1) if base else "RefCounted",
            "inner": {m.group(1): m.group(2) or "RefCounted" for m in INNER.finditer(text)},
            "alias": dict(ALIAS.findall(text)),
        }
        self.by_path[path] = entry
        name = CLASS_NAME.search(text)
        if name:
            self.by_name.setdefault(name.group(1), entry)

    def _script(self, ref, entry):
        ref = ref.strip("\"'")
        if ref.startswith("res://"):
            return self.by_path.get(ref[6:])
        return self.by_path.get(os.path.normpath(os.path.join(os.path.dirname(entry["path"]), ref)))

    def freeable(self, name, entry, depth=0):
        """Whether `name`, written in the script `entry`, is an Object that something can free."""
        if depth > 40 or entry is None:
            return False
        if name[0] in "\"'":
            script = self._script(name, entry)
            return script is not None and self.freeable(script["base"], script, depth + 1)
        head, _, rest = name.partition(".")
        if head in entry["alias"]:
            script = self._script(entry["alias"][head], entry)
        elif rest:
            script = self.by_name.get(head)
        elif head in entry["inner"]:
            base = entry["inner"][head]
            return base != head and self.freeable(base, entry, depth + 1)
        else:
            script = self.by_name.get(head)
            if script is None:
                return head in FREEABLE
        if script is None:
            return False
        if rest:
            return rest in script["inner"] and self.freeable(rest, script, depth + 1)
        return self.freeable(script["base"], script, depth + 1)


def problems(path, text, classes):
    if path.startswith(("examples/", "tests/")) or "/examples/" in path or "/tests/" in path:
        return []
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if "Dictionary[" not in line or ALLOW in line:
            continue
        for m in DECL.finditer(code_part(line)):
            if classes.freeable(m.group(1), classes.by_path[path]):
                out.append(f"{path}:{n}: Dictionary keyed by {m.group(1)}, which can be freed ({line.strip()[:80]})")
    return out


def read(root, rel):
    try:
        with open(os.path.join(root, rel), encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def all_scripts(root):
    """Every .gd under root, the linked addons included (each real directory once)."""
    seen = set()
    for d, dirs, files in os.walk(root, followlinks=True):
        real = os.path.realpath(d)
        if real in seen:
            dirs[:] = []
            continue
        seen.add(real)
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for f in sorted(files):
            if f.endswith(".gd"):
                yield os.path.relpath(os.path.join(d, f), root).replace(os.sep, "/")


def check(root):
    tracked = subprocess.run(["git", "-C", root, "ls-files", "*.gd"], capture_output=True, text=True,
                             check=True).stdout.splitlines()
    texts = {p: read(root, p) for p in tracked}
    texts = {p: t for p, t in texts.items() if t is not None}
    if not any("Dictionary[" in t for t in texts.values()):
        return []
    classes = Classes()
    for p, t in texts.items():
        classes.add(p, t)
    for p in all_scripts(root):
        if p not in texts:
            t = read(root, p)
            if t is not None:
                classes.add(p, t)
    return [b for p, t in texts.items() for b in problems(p, t, classes)]


def main(argv):
    bad = check(argv[1] if len(argv) > 1 else ".")
    for b in bad:
        print(b)
    if bad:
        print(f"{len(bad)} dictionary(ies) typed by a freeable key. Leave the dictionary untyped or key it by "
              "instance id.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
