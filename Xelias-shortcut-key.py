bl_info = {
    "name": "Xelias的快捷按键",
    "author": "CodeBuddy",
    "version": (1, 11, 0),
    "blender": (3, 0, 0),
    "location": "View3D > 侧边栏 > 工具",
    "description": "法线缝合线、网格与资源整理、按面摆平/水平、物体对齐(Alt+D)、相机标记、360°相机、灯光链接和打印DPI计算",
    "warning": "",
    "doc_url": "https://github.com/ghostltx/Xelias-shortcut-key",
    "category": "Mesh",
}

import bpy
import bmesh
from mathutils import Vector, Matrix, Euler
import bpy.utils.previews
import base64
import tempfile
import shutil
import math
import re
import os


HAS_LIGHT_LINKING = "light_linking" in bpy.types.Object.bl_rna.properties


def _editable(obj):
    return getattr(obj, "is_editable", obj.library is None)


def _selected_meshes(context):
    return [obj for obj in context.selected_objects
            if obj.type == 'MESH' and obj.data and _editable(obj)]


def _missing_image(img):
    if not _editable(img) or img.packed_file or getattr(img, "packed_files", ()):
        return False
    if img.source not in {'FILE', 'SEQUENCE', 'TILED'} or not img.filepath:
        return False
    path = bpy.path.abspath(img.filepath, library=img.library)
    if img.source == 'TILED':
        paths = []
        for tile in img.tiles:
            u = (tile.number - 1001) % 10 + 1
            v = (tile.number - 1001) // 10 + 1
            paths.append(path.replace('<UDIM>', str(tile.number)).replace('<UVTILE>', f'u{u}_v{v}'))
        for tile_path in paths:
            try:
                os.stat(tile_path)
                return False
            except FileNotFoundError:
                continue
            except OSError:
                return False
        return bool(paths)
    if img.source == 'SEQUENCE' and not os.path.isfile(path):
        # The stored first frame may be missing while later frames still exist.
        directory, name = os.path.split(path)
        match = re.match(r'^(.*?)(\d+)(\.[^.]+)$', name)
        if not match:
            return False
        prefix, digits, suffix = match.groups()
        pattern = re.compile(re.escape(prefix) + r'\d{' + str(len(digits)) + '}' + re.escape(suffix))
        try:
            with os.scandir(directory) as entries:
                return not any(pattern.fullmatch(e.name) and e.is_file() for e in entries)
        except FileNotFoundError:
            return True
        except OSError:
            return False
    try:
        os.stat(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


class OBJECT_OT_add_linear_color_custom_property(bpy.types.Operator):
    """给选中对象添加 color 自定义属性"""
    bl_idname = "object.add_linear_color_custom_property"
    bl_label = "添加 color 属性"
    bl_description = "给选中对象添加 Float Array / Linear Color / 长度 3 的 color 自定义属性"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return any(_editable(obj) for obj in context.selected_objects)

    def execute(self, context):
        selected_objects = context.selected_objects

        if not selected_objects:
            self.report({'WARNING'}, "请先选择对象/实例")
            return {'CANCELLED'}

        count = 0
        for obj in selected_objects:
            if not _editable(obj) or "color" in obj:
                continue
            obj["color"] = [1.0, 1.0, 1.0]
            count += 1

            ui = obj.id_properties_ui("color")
            ui.update(
                min=0.0,
                max=1.0,
                soft_min=0.0,
                soft_max=1.0,
                step=0.1,
                precision=3,
                subtype='COLOR',
                description=""
            )

        self.report({'INFO'}, f"已添加 {count} 个 color 属性，保留已有属性并跳过只读对象")
        return {'FINISHED'} if count else {'CANCELLED'}


class OBJECT_OT_clear_selected_vertex_groups(bpy.types.Operator):
    """清除所选网格对象的全部顶点组"""
    bl_idname = "object.clear_selected_vertex_groups"
    bl_label = "清除所选顶点组"
    bl_description = "清除当前选中网格对象的全部顶点组；不会删除模型或骨骼修改器"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and any(_editable(obj.data) for obj in _selected_meshes(context))

    def execute(self, context):
        mesh_objects = [obj for obj in _selected_meshes(context)
                        if _editable(obj.data) and obj.vertex_groups]
        shared = [obj for obj in mesh_objects if obj.data.users > 1]
        for obj in shared:
            obj.data = obj.data.copy()
        group_count = sum(len(obj.vertex_groups) for obj in mesh_objects)

        for obj in mesh_objects:
            obj.vertex_groups.clear()

        self.report(
            {'INFO'},
            f"已清除 {len(mesh_objects)} 个模型的 {group_count} 个顶点组"
        )
        return {'FINISHED'}


class OBJECT_OT_make_selected_meshes_single_user(bpy.types.Operator):
    """为选中的网格对象创建独立 Mesh 数据"""
    bl_idname = "object.make_selected_meshes_single_user"
    bl_label = "独立化选中网格"
    bl_description = "复制选中对象的多用户 Mesh 数据，避免应用修改器时出现“无法应用一个多用户”错误"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and bool(_selected_meshes(context))

    def execute(self, context):
        mesh_objects = _selected_meshes(context)
        shared_objects = [obj for obj in mesh_objects if obj.data.users > 1 or not _editable(obj.data)]

        for obj in shared_objects:
            obj.data = obj.data.copy()

        if shared_objects:
            self.report(
                {'INFO'},
                f"已独立化 {len(shared_objects)} 个对象的 Mesh 数据"
            )
        else:
            self.report({'INFO'}, "选中的网格已经都是单用户数据")

        return {'FINISHED'}


class OBJECT_OT_xelias_flatten_by_selected_face(bpy.types.Operator):
    """按退出编辑模式前选中的面，把物体摆平（该面法线对齐世界坐标方向）"""
    bl_idname = "object.xelias_flatten_by_selected_face"
    bl_label = "按所选面水平"
    bl_description = (
        "在编辑模式里给每个物体选好一个面，退出编辑模式后点这个按钮，"
        "会以该面为基准把物体调整水平（支持同时处理多个物体，各自使用自己选中的面）"
    )
    bl_options = {'REGISTER', 'UNDO'}

    direction: bpy.props.EnumProperty(
        name="朝向",
        description="摆平后，所选面的法线朝向",
        items=(
            ('UP', "朝上水平 (+Z)", "所选面摆平后朝上（水平朝上）"),
            ('DOWN', "朝下贴地 (-Z)", "所选面摆平后朝下（该面贴地）"),
            ('NEAREST', "最近轴调平", "将所选面法线对齐到最近的世界坐标轴，保持大体朝向并消除倾斜"),
        ),
        default='UP',
    )

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and bool(_selected_meshes(context))

    def execute(self, context):
        mesh_objects = _selected_meshes(context)
        if not mesh_objects:
            self.report({'WARNING'}, "请先选中至少一个网格物体")
            return {'CANCELLED'}

        cardinal_axes = (
            Vector((1.0, 0.0, 0.0)),
            Vector((-1.0, 0.0, 0.0)),
            Vector((0.0, 1.0, 0.0)),
            Vector((0.0, -1.0, 0.0)),
            Vector((0.0, 0.0, 1.0)),
            Vector((0.0, 0.0, -1.0)),
        )

        processed = 0
        multi_face_names = []
        skipped_names = []

        for obj in mesh_objects:
            mesh = obj.data
            polys = [p for p in mesh.polygons if p.select]
            if not polys:
                skipped_names.append(obj.name)
                continue
            active_idx = getattr(mesh.polygons, "active", -1)
            if 0 <= active_idx < len(mesh.polygons) and mesh.polygons[active_idx].select:
                poly = mesh.polygons[active_idx]
            else:
                if len(polys) > 1:
                    multi_face_names.append(obj.name)
                poly = polys[0]

            try:
                normal_matrix = obj.matrix_world.inverted_safe().to_3x3().transposed()
            except Exception:
                normal_matrix = obj.matrix_world.to_3x3()
            world_normal = normal_matrix @ poly.normal
            if world_normal.length_squared < 1e-12:
                skipped_names.append(obj.name)
                continue
            world_normal.normalize()

            if self.direction == 'UP':
                target = Vector((0.0, 0.0, 1.0))
            elif self.direction == 'DOWN':
                target = Vector((0.0, 0.0, -1.0))
            else:
                target = max(cardinal_axes, key=lambda axis: world_normal.dot(axis))

            pivot = obj.matrix_world @ poly.center
            delta_quat = world_normal.rotation_difference(target)
            rotation = delta_quat.to_matrix().to_4x4()
            obj.matrix_world = (
                Matrix.Translation(pivot)
                @ rotation
                @ Matrix.Translation(-pivot)
                @ obj.matrix_world
            )
            processed += 1

        context.view_layer.update()

        if processed == 0:
            self.report({'WARNING'}, "没有检测到任何已选中的面，请先在编辑模式里选中一个面")
            return {'CANCELLED'}

        messages = [f"已按所选面调整水平 {processed} 个模型"]
        if multi_face_names:
            messages.append(f"{len(multi_face_names)} 个模型选中了多个面，已使用第一个面")
        if skipped_names:
            messages.append(f"{len(skipped_names)} 个模型没有选中的面，已跳过")
        self.report({'INFO'}, "；".join(messages))
        return {'FINISHED'}


class FILE_OT_clean_missing_resources(bpy.types.Operator):
    """清理找不到文件的外部资源"""
    bl_idname = "file.clean_missing_resources"
    bl_label = "清理丢失资源"
    bl_description = "删除找不到文件且未打包的贴图，解决保存时“无法打包文件”的报错（不改变自动打包设置）"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        removed = []
        for img in list(bpy.data.images):
            if _missing_image(img):
                removed.append(img.name)
                bpy.data.images.remove(img)

        if removed:
            print("已清理丢失资源:", removed)
            self.report({'INFO'}, f"已清理 {len(removed)} 个丢失贴图")
        else:
            self.report({'INFO'}, "没有发现丢失贴图")
        return {'FINISHED'}


class SCENE_OT_create_camera_timeline_markers(bpy.types.Operator):
    """按相机名称的自然顺序创建时间轴标记"""
    bl_idname = "scene.create_camera_timeline_markers"
    bl_label = "按相机创建标记"
    bl_description = "按名称排序并重建普通相机的标记，保留 360° 相机的帧范围"
    bl_options = {'REGISTER', 'UNDO'}

    clear_all_markers: bpy.props.BoolProperty(
        name="清除全部旧标记",
        description="同时删除未绑定相机的标记，保留 360° 相机的标记",
        default=False,
    )

    def execute(self, context):
        scene = context.scene
        all_cameras = [obj for obj in scene.objects if obj.type == 'CAMERA']
        orbits = {cam for cam in all_cameras if _orbit_has_rig(cam, _orbit_subject(cam))}
        cameras = [cam for cam in all_cameras if cam not in orbits]

        def natural_sort_key(name):
            return [
                (1, int(part)) if part.isdigit() else (0, part.casefold())
                for part in re.split(r'(\d+)', name)
            ]

        cameras.sort(key=lambda camera: natural_sort_key(camera.name))

        if not cameras:
            self.report({'WARNING'}, "当前场景没有普通相机，未修改帧范围和标记")
            return {'CANCELLED'}

        def orbit_end(camera, start):
            return start + max(1, camera.get('orbit_frame_count', 1)) - 1

        occupied = [orbit_end(cam, cam.get('orbit_start', 1)) for cam in orbits]
        occupied.extend(orbit_end(marker.camera, marker.frame) for marker in scene.timeline_markers
                        if marker.camera in orbits)
        start = max([0] + occupied) + 1
        end = start + len(cameras) - 1
        if end > 1048574:
            self.report({'WARNING'}, "相机标记已接近时间轴上限")
            return {'CANCELLED'}

        for marker in list(scene.timeline_markers):
            if marker.camera not in orbits and (self.clear_all_markers or marker.camera is not None):
                scene.timeline_markers.remove(marker)

        scene.frame_end = end
        scene.frame_start = start

        for frame, camera in enumerate(cameras, start=start):
            marker = scene.timeline_markers.new(name=camera.name, frame=frame)
            marker.camera = camera

        self.report({'INFO'}, f"已为 {len(cameras)} 个相机设置帧范围和时间轴标记")
        return {'FINISHED'}


# Product turntable. Keep all rig data native so saved files play without the add-on.
_ORBIT_ID = 'xelias_product_orbit_v2'
_ORBIT_LENS = 85.0
_ORBIT_FILL = 0.84  # 8% padding on each side at the widest point of the orbit
_ORBIT_STEP = 15.0
_ORBIT_KEYS = ('orbit_target', 'orbit_start', 'orbit_frame_count', 'orbit_step_degrees',
               'orbit_elevation_degrees', 'orbit_geometry_count', 'orbit_requested_step')
_PRODUCT_TYPES = {'MESH', 'CURVE', 'FONT', 'SURFACE', 'META', 'VOLUME', 'POINTCLOUD', 'CURVES'}


def _orbit_target(obj):
    return obj is not None and obj.type == 'EMPTY' and not obj.get(_ORBIT_ID)


def _orbit_subject(camera):
    if camera and camera.type == 'CAMERA' and camera.get(_ORBIT_ID):
        return next((c.target for c in camera.constraints if c.type == 'TRACK_TO'), None)


def _active_target(context):
    active = context.active_object
    if _orbit_target(active) and active.select_get():
        return active
    selected = [o for o in context.selected_objects if _orbit_target(o)]
    if selected:
        return selected[0] if len(selected) == 1 else None
    subject = _orbit_subject(active)
    if subject and context.view_layer.objects.get(subject.name) == subject:
        return subject
    unique = None
    for obj in context.view_layer.objects:
        if _orbit_target(obj) and obj.visible_get():
            if unique is not None:
                return None
            unique = obj
    return unique


def _orbit_count(step):
    # Snap the count, not the last image: a 7 degree request yields 51 equal gaps.
    return max(2, int(360.0 / step + 0.5))


def _orbit_has_rig(camera, target):
    if not target or _orbit_subject(camera) != target:
        return False
    rig = camera.parent
    if rig == target:
        return True
    return bool(rig and rig.get(_ORBIT_ID) and rig.type == 'EMPTY' and
                any(c.type == 'COPY_LOCATION' and c.target == target for c in rig.constraints))


def _orbit_name(scene, elevation):
    fps = scene.render.fps / scene.render.fps_base
    return f'360-{elevation:.1f}'.removesuffix('.0') + f'°-{fps:.6g}fps'


def _orbit_start(scene, camera, count):
    own = None
    occupied = []
    for marker in scene.timeline_markers:
        cam = marker.camera
        if cam is None:
            continue
        if (cam == camera and marker.frame == cam.get('orbit_start') and own is None):
            own = marker
            continue
        span = max(1, int(cam.get('orbit_frame_count', 1))) if cam.get(_ORBIT_ID) else 1
        occupied.append((marker.frame, marker.frame + span - 1))
    for cam in scene.objects:
        if cam != camera and _orbit_subject(cam):
            start = cam.get('orbit_start', 1)
            span = max(1, cam.get('orbit_frame_count', 1))
            occupied.append((start, start + span - 1))
    if own and not any(a < own.frame + count and b >= own.frame for a, b in occupied):
        return own.frame, own
    return max([0] + [b for a, b in occupied]) + 1, own


def _renderable_collections(layer):
    if not layer.exclude and not layer.collection.hide_render:
        yield layer.collection
        for child in layer.children:
            yield from _renderable_collections(child)


def _product_geometry(context, target, center):
    """Explicit mesh selection > product hierarchy > ordinary unparented products."""
    from mathutils import Vector
    graph = context.evaluated_depsgraph_get()
    collections = set(_renderable_collections(context.view_layer.layer_collection))
    selected = {o for o in context.selected_objects if o.type in _PRODUCT_TYPES}
    descendants = set(target.children_recursive) | {target}
    pools = [[], [], []]
    for inst in graph.object_instances:
        ob = inst.object
        if (ob.type not in _PRODUCT_TYPES or ob.hide_render or not inst.show_self or
                not getattr(ob, 'visible_camera', True)):
            continue
        owner = (inst.parent if inst.is_instance and inst.parent else ob).original
        if owner.hide_render or not any(col in collections for col in owner.users_collection):
            continue
        if not ob.bound_box or all(tuple(v) == (-1, -1, -1) for v in ob.bound_box):
            continue
        # Copy evaluated references while iterating. DepsgraphObjectInstance is transient.
        matrix = inst.matrix_world.copy()
        corners = [matrix @ Vector(v) - center for v in ob.bound_box]
        if ob.type == 'MESH' and not len(ob.data.vertices):
            continue
        item = (ob.data if ob.type == 'MESH' else None, matrix, corners)
        if owner in selected:
            pools[0].append(item)
        if owner in descendants:
            pools[1].append(item)
        pools[2].append(item)
    if pools[0] or pools[1]:
        return pools[0] or pools[1]
    # Ignore studio floors and backdrops only in automatic scene-wide discovery.
    # Keep isolated flat products, and allow explicit selection to override this.
    products = []
    for item in pools[2]:
        mesh, matrix, corners = item
        extent = [max(v[i] for v in corners) - min(v[i] for v in corners) for i in range(3)]
        flat = min(extent) < 1e-5 * max(extent)
        if mesh and flat and len(mesh.polygons) <= 2 and len(pools[2]) > 1:
            continue
        products.append(item)
    return products or pools[2]


def _orbit_points(context, target, center):
    import numpy as np

    pieces = _product_geometry(context, target, center)
    clouds = []
    for mesh, matrix, corners in pieces:
        if mesh and len(mesh.vertices) > 8:
            vertices = np.empty((len(mesh.vertices), 3), dtype=np.float32)
            mesh.vertices.foreach_get('co', vertices.ravel())
            matrix.translation -= center
            transform = np.asarray(matrix, dtype=np.float64)
            clouds.append(vertices @ transform[:3, :3].T + transform[:3, 3])
        else:
            clouds.append(np.asarray(corners, dtype=np.float64))
    if not clouds:
        return None, 0
    x, y, z = np.ascontiguousarray(np.concatenate(clouds).T)
    return (x, y, z, np.hypot(x, y)), len(pieces)


def _orbit_fit_distance(scene, data, points, elevation):
    """Fit the full orbit with the Empty at the center of the camera frame."""
    import numpy as np
    frame = data.view_frame(scene=scene)
    slopes_x = [p.x / -p.z for p in frame]
    slopes_y = [p.y / -p.z for p in frame]
    tx = _ORBIT_FILL * (max(slopes_x) - min(slopes_x)) / 2
    ty = _ORBIT_FILL * (max(slopes_y) - min(slopes_y)) / 2
    c, s = math.cos(elevation), math.sin(elevation)
    planes = ((math.hypot(c, 1 / tx), s),
              (abs(c - s / ty), s + c / ty),
              (abs(c + s / ty), s - c / ty))
    distance = 0.0
    if points is not None:
        _, _, z, radius = points
        for radial, vertical in planes:
            distance = max(distance, float(np.max(radial * radius + vertical * z)))
    if not math.isfinite(distance):
        raise ValueError('产品坐标异常，请检查模型')
    return distance * 1.0001


def _orbit_azimuth(center, horizontal):
    return math.asin(-center.x / horizontal) if abs(center.x) <= horizontal else 0.0


def _orbit_group(context, target, camera):
    return [peer for peer in context.scene.objects if peer != camera and _orbit_has_rig(peer, target)]


def _orbit_elevation(camera):
    return math.radians(camera.get('orbit_elevation_degrees', 20.0))


def _orbit_group_distance(scene, center, points, peers):
    distance = 0.0
    for camera in peers:
        current = (camera.matrix_world.translation - center).length
        required = _orbit_fit_distance(scene, camera.data, points, _orbit_elevation(camera))
        # Keep the existing distance if it already fits the whole group.
        distance = max(distance, current, required)
    return distance


def _orbit_shared_distance(scene, data, center, points, elevation, peer_distance):
    distance = max(_orbit_fit_distance(scene, data, points, elevation), peer_distance)
    if distance > 1e-6:
        return distance
    reference = scene.camera
    distance = (reference.matrix_world.translation - center).length if reference else 0.0
    return distance if distance > 1e-6 else 5.0


def _set_orbit_drivers(camera, expressions):
    for index in range(2):
        if index not in expressions:
            camera.driver_remove('location', index)
            continue
        curve = camera.driver_add('location', index)
        curve.driver.type = 'SCRIPTED'
        curve.driver.expression = expressions[index]


def _orbit_can_update(camera):
    data = camera.data
    animation = camera.animation_data
    data_animation = data.animation_data
    return (all(_editable(block) for block in (camera, data)) and data.users == 1 and
            len(camera.users_scene) == 1 and
            (not animation or not (animation.action or animation.nla_tracks or any(
                driver.data_path != 'location' or driver.array_index not in (0, 1) or
                driver.driver.type != 'SCRIPTED' or driver.driver.variables
                for driver in animation.drivers))) and
            (not data_animation or not (data_animation.drivers or data_animation.nla_tracks or
                                        (data_animation.action and not data_animation.action.get(_ORBIT_ID)))))


def _orbit_path_state(camera):
    animation = camera.animation_data
    expressions = {fc.array_index: fc.driver.expression for fc in animation.drivers} if animation else {}
    return (camera.parent, camera.matrix_parent_inverse.copy(), camera.location.copy(),
            camera.data.clip_start, camera.data.clip_end, expressions)


def _restore_orbit_path(camera, state):
    camera.parent, camera.matrix_parent_inverse, camera.location = state[:3]
    camera.data.clip_start, camera.data.clip_end = state[3:5]
    _set_orbit_drivers(camera, state[5])


def _set_orbit_path(camera, target, parent_inverse, center, distance, elevation, start, count):
    horizontal = distance * math.cos(elevation)
    azimuth = _orbit_azimuth(center, horizontal)
    camera.parent = target
    camera.matrix_parent_inverse = parent_inverse
    camera.location = (horizontal * math.sin(azimuth), -horizontal * math.cos(azimuth),
                       distance * math.sin(elevation))
    phase = f'({azimuth!r}+min(max(frame-{start},0),{count})*{math.tau / count!r})'
    _set_orbit_drivers(camera, {0: f'{horizontal!r}*sin{phase}', 1: f'{-horizontal!r}*cos{phase}'})


def _orbit_clip(data, distance):
    data.clip_start = max(1e-6, distance / 1000)
    data.clip_end = max(100.0, distance * 100)


def _orbit_camera_collection(context, target):
    renderable = set(_renderable_collections(context.view_layer.layer_collection))
    return next((col for col in target.users_collection if col in renderable and _editable(col)),
                context.scene.collection)


def _orbit_camera_view(space, camera):
    if space.use_local_camera:
        space.camera = camera
    region = space.region_3d
    region.view_camera_offset = (0, 0)
    region.view_camera_zoom = 0
    region.view_perspective = 'CAMERA'


def _orbit_activate(context, cam, start, count):
    scene = context.scene
    scene.frame_end = start + count - 1
    scene.frame_start = start
    scene.frame_step = 1
    scene.use_preview_range = False
    scene.render.use_border = False
    scene.frame_set(start)
    scene.camera = cam
    context.view_layer.update()


def _orbit_show_camera(context, cam):
    for obj in list(context.selected_objects):
        obj.select_set(False)
    cam.select_set(True)
    context.view_layer.objects.active = cam
    if context.area and context.area.type == 'VIEW_3D':
        _orbit_camera_view(context.area.spaces.active, cam)


class SCENE_OT_xelias_create_orbit_camera(bpy.types.Operator):
    bl_idname = 'scene.xelias_create_orbit_camera'
    bl_label = '生成 360° 相机'
    bl_description = '预览俯视角度，始终对准空物体并绕其旋转'
    bl_options = {'REGISTER', 'UNDO'}

    target: bpy.props.StringProperty(name='目标空物体', options={'HIDDEN', 'SKIP_SAVE'})
    camera_name: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    elevation: bpy.props.FloatProperty(name='俯视角度 (°)', min=0, max=89, default=20, precision=1)
    step: bpy.props.FloatProperty(name='每张转角 (°)', min=0.5, max=180, default=_ORBIT_STEP,
                                  precision=2, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and not bpy.app.is_job_running('RENDER')

    def execute(self, context):
        self._end_preview()
        scene = context.scene
        target = scene.objects.get(self.target) if self.target else _active_target(context)
        if not _orbit_target(target) or context.view_layer.objects.get(target.name) != target:
            self.report({'WARNING'}, '请先选中产品中心的空物体')
            return {'CANCELLED'}
        self.target = target.name
        count = _orbit_count(self.step)
        cam = scene.objects.get(self.camera_name) if self.camera_name else None
        if self.camera_name and (not _orbit_has_rig(cam, target) or
                                 context.view_layer.objects.get(cam.name) != cam):
            self.report({'WARNING'}, '找不到要调整的环绕相机')
            return {'CANCELLED'}
        peers = _orbit_group(context, target, cam)
        for camera in ([cam] if cam else []) + peers:
            if not _orbit_can_update(camera):
                self.report({'WARNING'}, f'无法统一距离，{camera.name} 已共享或另有动画')
                return {'CANCELLED'}
        start, marker = _orbit_start(scene, cam, count)
        if start + count > 1048574:
            self.report({'WARNING'}, '现有相机标记已接近时间轴上限')
            return {'CANCELLED'}
        render = scene.render
        old_frame, sub = scene.frame_current, scene.frame_subframe
        previous = scene.camera
        old_range = (scene.frame_start, scene.frame_end, scene.frame_step,
                     scene.use_preview_range, render.use_border)
        fresh = cam is None
        legacy_axis = cam.parent if cam and cam.parent != target else None
        data = cam.data if cam else None
        added_marker = marker is None
        old_marker = marker.frame if marker else None
        old_centering = None
        if not fresh:
            old_centering = data.animation_data and data.animation_data.action
            old_path = _orbit_path_state(cam)
            old_data = (data.shift_x, data.shift_y, data.type)
            old_properties = {k: cam.get(k) for k in _ORBIT_KEYS}
        touched_peers = []
        try:
            scene.frame_set(start)
            parent_matrix = target.evaluated_get(context.evaluated_depsgraph_get()).matrix_world.copy()
            center = parent_matrix.translation
            # At setup, cancel the Empty's rotation and scale so the orbit is
            # circular in world space, while inheriting its position.
            parent_inverse = parent_matrix.to_3x3().inverted().to_4x4()
            angle = math.radians(self.elevation)
            if fresh:
                name = _orbit_name(scene, self.elevation)
                data = bpy.data.cameras.new(name)
                data.lens = _ORBIT_LENS
                data.passepartout_alpha = 0.9
            data.type = 'PERSP'
            points, pieces = _orbit_points(context, target, center)
            peer_distance = _orbit_group_distance(scene, center, points, peers)
            distance = _orbit_shared_distance(scene, data, center, points, angle, peer_distance)
            collection = _orbit_camera_collection(context, target)
            if fresh:
                cam = bpy.data.objects.new(name, data)
                collection.objects.link(cam)
                cam[_ORBIT_ID] = True
                track = cam.constraints.new('TRACK_TO')
                track.target = target
                track.track_axis = 'TRACK_NEGATIVE_Z'
                track.up_axis = 'UP_Y'
            if old_centering:
                data.animation_data.action = None
            data.shift_x = data.shift_y = 0.0
            _set_orbit_path(cam, target, parent_inverse, center, distance, angle, start, count)
            _orbit_clip(data, distance)
            for peer in peers:
                touched_peers.append((peer, _orbit_path_state(peer)))
                if peer.parent == target:
                    _set_orbit_path(peer, target, parent_inverse, center, distance, _orbit_elevation(peer),
                                    peer['orbit_start'], peer['orbit_frame_count'])
                else:
                    # A previously saved camera may still use a rotating parent.
                    peer.location = peer.location.normalized() * distance
                _orbit_clip(peer.data, distance)
            values = (target.name, start, count, 360.0 / count, self.elevation, pieces, self.step)
            for key, value in zip(_ORBIT_KEYS, values):
                cam[key] = value
            if added_marker:
                marker = scene.timeline_markers.new(cam.name, frame=start)
                marker.camera = cam
            else:
                marker.frame = start
            _orbit_activate(context, cam, start, count)
        except Exception as exc:
            for peer, path in reversed(touched_peers):
                _restore_orbit_path(peer, path)
            if fresh:
                if marker is not None and added_marker:
                    scene.timeline_markers.remove(marker)
                if cam and bpy.data.objects.get(cam.name) == cam:
                    bpy.data.objects.remove(cam, do_unlink=True)
                if data and data.users == 0:
                    bpy.data.cameras.remove(data)
            else:
                if added_marker and marker:
                    scene.timeline_markers.remove(marker)
                elif marker:
                    marker.frame = old_marker
                _restore_orbit_path(cam, old_path)
                data.shift_x, data.shift_y, data.type = old_data
                for key, value in old_properties.items():
                    if value is None:
                        cam.pop(key, None)
                    else:
                        cam[key] = value
                if data.animation_data:
                    data.animation_data.action = old_centering
            scene.frame_start, scene.frame_end, scene.frame_step, scene.use_preview_range, render.use_border = old_range
            scene.frame_set(old_frame, subframe=sub)
            scene.camera = previous
            context.view_layer.update()
            self.report({'ERROR'}, f'环绕相机创建失败，原设置已恢复：{exc}')
            return {'CANCELLED'}

        name = _orbit_name(scene, self.elevation)
        if not (cam.name == name or cam.name.startswith(name + '.')):
            cam.name = name
        data.name = cam.name
        marker.name = cam.name
        _orbit_show_camera(context, cam)
        if legacy_axis and collection != scene.collection and tuple(cam.users_collection) == (scene.collection,):
            collection.objects.link(cam)
            scene.collection.objects.unlink(cam)
        if legacy_axis and not legacy_axis.children and _editable(legacy_axis):
            # Only retire an unused axis made by this add-on.
            if not legacy_axis.use_fake_user and legacy_axis.users == len(legacy_axis.users_collection):
                old_action = legacy_axis.animation_data and legacy_axis.animation_data.action
                bpy.data.objects.remove(legacy_axis, do_unlink=True)
                if old_action and old_action.get(_ORBIT_ID) and old_action.users == 0:
                    bpy.data.actions.remove(old_action)
        if old_centering and old_centering.users == 0:
            bpy.data.actions.remove(old_centering)
        status = '共享取景距离' if peers else '自动取景'
        if not pieces and not peers:
            status = '未检测到产品几何，已使用备用距离'
        self.report({'INFO'}, f'{count} 张 · {360.0 / count:.2f}°/张 · {status}')
        return {'FINISHED'}

    def invoke(self, context, event):
        target = _active_target(context)
        if not target:
            self.report({'WARNING'}, '请先选中产品中心的空物体')
            return {'CANCELLED'}
        self.target = target.name
        camera = context.scene.objects.get(self.camera_name) if self.camera_name else None
        if self.camera_name and not _orbit_has_rig(camera, target):
            self.report({'WARNING'}, '找不到要调整的环绕相机')
            return {'CANCELLED'}
        if camera:
            self.elevation = camera.get('orbit_elevation_degrees', 20.0)
            self.step = camera.get('orbit_requested_step', _ORBIT_STEP)
        try:
            if context.area and context.area.type == 'VIEW_3D':
                self._begin_preview(context, target, camera)
            return context.window_manager.invoke_props_dialog(self, width=360)
        except Exception as exc:
            self._end_preview()
            self.report({'ERROR'}, f'无法打开相机预览：{exc}')
            return {'CANCELLED'}

    def _begin_preview(self, context, target, camera):
        area, scene = context.area, context.scene
        space = area.spaces.active
        region = space.region_3d
        center = target.evaluated_get(context.evaluated_depsgraph_get()).matrix_world.translation.copy()
        points, _ = _orbit_points(context, target, center)
        peers = _orbit_group(context, target, camera)
        peer_distance = _orbit_group_distance(scene, center, points, peers)
        snapshot = (space.use_local_camera, space.camera, region.view_perspective,
                    region.view_camera_offset[:], region.view_camera_zoom)
        data = bpy.data.cameras.new('360° 实时预览')
        preview = bpy.data.objects.new(data.name, data)
        self._preview = (area, space, snapshot, preview, center, points, peer_distance, None)
        data.lens = camera.data.lens if camera else _ORBIT_LENS
        if camera:
            data.sensor_fit = camera.data.sensor_fit
            data.sensor_width = camera.data.sensor_width
            data.sensor_height = camera.data.sensor_height
        data.passepartout_alpha = 0.9
        preview.hide_select = True
        self._update_preview(context)
        scene.collection.objects.link(preview)
        space.use_local_camera = True
        _orbit_camera_view(space, preview)
        area.tag_redraw()

    def _update_preview(self, context):
        state = getattr(self, '_preview', None)
        if state is None or state[-1] == self.elevation:
            return
        from mathutils import Vector

        area, space, snapshot, preview, center, points, peer_distance, _ = state
        angle = math.radians(self.elevation)
        data = preview.data
        distance = _orbit_shared_distance(context.scene, data, center, points, angle, peer_distance)
        radius = distance * math.cos(angle)
        azimuth = _orbit_azimuth(center, radius)
        offset = Vector((radius * math.sin(azimuth), -radius * math.cos(azimuth),
                         distance * math.sin(angle)))
        preview.location = center + offset
        preview.rotation_euler = (-offset).to_track_quat('-Z', 'Y').to_euler()
        _orbit_clip(data, distance)
        self._preview = (*state[:-1], self.elevation)
        area.tag_redraw()

    def _end_preview(self):
        state = getattr(self, '_preview', None)
        if state is None:
            return
        self._preview = None
        area, space, snapshot, preview, *_ = state
        local, camera, perspective, offset, zoom = snapshot
        try:
            space.camera = camera
            space.use_local_camera = local
            region = space.region_3d
            region.view_camera_offset = offset
            region.view_camera_zoom = zoom
            region.view_perspective = perspective
            area.tag_redraw()
        except ReferenceError:
            pass  # The viewport was closed while the dialog was open.
        data = preview.data
        bpy.data.objects.remove(preview, do_unlink=True)
        bpy.data.cameras.remove(data)

    def cancel(self, context):
        self._end_preview()

    def check(self, context):
        self._update_preview(context)
        return True

    def draw(self, context):
        layout = self.layout
        if self.camera_name:
            layout.label(text=f'调整 · {self.camera_name}', icon='OUTLINER_OB_CAMERA')
        layout.label(text=f'产品中心 · {self.target}', icon='EMPTY_AXIS')
        fields = layout.column(align=True)
        fields.prop(self, 'elevation', slider=True)
        fields.prop(self, 'step')
        count = _orbit_count(self.step)
        actual = 360.0 / count
        layout.label(text=f'整圈 {count} 张 · {actual:.2f}°/张', icon='FILE_IMAGE')
        if abs(actual - self.step) > 0.0001:
            layout.label(text='已微调转角，让整圈均匀闭合', icon='INFO')
        layout.label(text='同一空物体下的相机共用取景距离')


class SCENE_OT_xelias_use_orbit_camera(bpy.types.Operator):
    bl_idname = 'scene.xelias_use_orbit_camera'
    bl_label = '使用这台 360° 相机'
    bl_description = '切换相机画面，并把渲染帧范围设为这台相机的一整圈'
    bl_options = {'UNDO'}

    camera_name: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return SCENE_OT_xelias_create_orbit_camera.poll(context)

    def execute(self, context):
        cam = context.view_layer.objects.get(self.camera_name)
        subject = _orbit_subject(cam)
        if not _orbit_has_rig(cam, subject):
            self.report({'WARNING'}, '找不到这台环绕相机')
            return {'CANCELLED'}
        start, count = cam.get('orbit_start', 1), cam.get('orbit_frame_count', 1)
        _orbit_activate(context, cam, start, count)
        _orbit_show_camera(context, cam)
        return {'FINISHED'}


class MESH_OT_select_by_normal_and_mark_seam(bpy.types.Operator):
    """选择相同法线面并标记缝合线"""
    bl_idname = "mesh.select_by_normal_and_mark_seam"
    bl_label = "选择相同法线面并标记缝合线"
    bl_options = {'REGISTER', 'UNDO'}

    angle_threshold: bpy.props.FloatProperty(
        name="法线角度阈值",
        description="判断法线相似的角度阈值（度）",
        default=5.0,
        min=0.0,
        max=180.0
    )

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == 'MESH' and context.mode == 'EDIT_MESH'

    def invoke(self, context, event):
        # 从场景属性获取阈值
        self.angle_threshold = context.scene.normal_angle_threshold
        return self.execute(context)

    def execute(self, context):
        # 获取当前编辑模式下的网格
        obj = context.edit_object
        me = obj.data
        bm = bmesh.from_edit_mesh(me)

        # 获取选中的面
        bm.normal_update()
        selected_faces = [f for f in bm.faces if f.select and not f.hide]

        if not selected_faces:
            self.report({'WARNING'}, "请先选择一个面")
            return {'CANCELLED'}

        target_normal = selected_faces[0].normal.copy()
        if target_normal.length_squared < 1e-16:
            self.report({'WARNING'}, "基准面的面积为零，无法比较法线")
            return {'CANCELLED'}
        cosine = math.cos(math.radians(self.angle_threshold))
        matches = {f for f in bm.faces if not f.hide and f.normal.length_squared > 1e-16
                   and f.normal.dot(target_normal) >= cosine - 1e-7}
        for face in bm.faces:
            face.select_set(False)
        for edge in bm.edges:
            edge.select_set(False)
        for vert in bm.verts:
            vert.select_set(False)
        for face in matches:
            face.select_set(True)
        # Only mark the active mesh. Other edit-mode objects retain their selection.
        for edge in bm.edges:
            count = sum(face in matches for face in edge.link_faces)
            if not edge.hide and count and (count < len(edge.link_faces) or edge.is_boundary):
                edge.seam = True
        context.tool_settings.mesh_select_mode = (False, False, True)
        bm.select_mode = {'FACE'}
        bm.select_flush_mode()
        bmesh.update_edit_mesh(me, loop_triangles=False, destructive=False)

        self.report({'INFO'}, "已选择相似法线面并标记边界为缝合线")
        return {'FINISHED'}

def _light_linking_states(collection):
    if collection is None:
        return {}
    return {
        obj: entry.light_linking.link_state
        for obj, entry in zip(collection.objects, collection.collection_objects)
    }


class OBJECT_OT_edit_light_linking(bpy.types.Operator):
    bl_idname = "object.xelias_edit_light_linking"
    bl_label = "编辑灯光链接"
    bl_options = {'UNDO'}

    action: bpy.props.EnumProperty(
        items=(
            ('ADD', "添加", "将选中物体加入活动灯光的光照接收列表"),
            ('REMOVE', "移除", "从活动灯光的光照接收列表移除选中物体的直接条目"),
        ),
        default='ADD',
        options={'SKIP_SAVE'},
    )

    @classmethod
    def description(cls, context, properties):
        if properties.action == 'REMOVE':
            return "最后选中灯光，从它的光照接收列表移除其他选中物体"
        return "最后选中灯光，将其他选中的接收物体加入它的光照接收列表"

    @classmethod
    def poll(cls, context):
        if not HAS_LIGHT_LINKING:
            return False
        light = context.active_object
        if context.mode != 'OBJECT' or light is None or light.type != 'LIGHT':
            cls.poll_message_set("请在物体模式中最后选中一盏灯光")
            return False
        if not getattr(light, "is_editable", light.library is None):
            cls.poll_message_set("请选中可编辑的灯光")
            return False
        selection = getattr(context, "selected_objects", ())
        if light not in selection or len(selection) < 2:
            cls.poll_message_set("请先选中接收物体，再最后选中灯光")
            return False
        return True

    def execute(self, context):
        light = context.active_object
        linking = light.light_linking
        original = linking.receiver_collection
        selected = set(context.selected_objects) - {light}
        before = _light_linking_states(original)
        removing = self.action == 'REMOVE'
        direct = selected.intersection(before)

        if removing and not direct:
            if original is not None and selected.intersection(original.all_objects):
                self.report({'INFO'}, "选中物体通过子集合链接，请在灯光链接列表中调整子集合")
            else:
                self.report({'INFO'}, "选中物体没有可移除的灯光链接")
            return {'CANCELLED'}

        collection = original
        if original is not None:
            if original.is_embedded_data:
                self.report({'WARNING'}, "灯光链接使用了场景根集合，请先切换到专用集合")
                return {'CANCELLED'}
            shared = original.users - original.use_fake_user > 1
            editable = getattr(original, "is_editable", original.library is None)
            if shared or not editable:
                collection = original.copy()
                collection.name = f"{light.name} 灯光链接"
                linking.receiver_collection = collection

        if removing:
            for obj in direct:
                collection.objects.unlink(obj)
            if selected.intersection(collection.all_objects):
                self.report({'INFO'}, f"已移除 {len(direct)} 个直接条目，部分物体仍通过子集合链接")
            else:
                self.report({'INFO'}, f"已移除 {len(direct)} 个物体的灯光链接")
            return {'FINISHED'}

        result = bpy.ops.object.light_linking_receivers_link('EXEC_DEFAULT', False, link_state='INCLUDE')
        collection = linking.receiver_collection
        after = _light_linking_states(collection)
        changed = sum(before.get(obj) != after.get(obj) for obj in selected)
        if 'FINISHED' in result and changed:
            self.report({'INFO'}, f"已添加 {changed} 个物体到灯光链接")
            return {'FINISHED'}

        if collection is not None and collection != original:
            linking.receiver_collection = original
            bpy.data.collections.remove(collection)
        self.report({'INFO'}, "没有可添加的接收物体，或选中物体已在灯光链接中")
        return {'CANCELLED'}



# ==============================================================================
# 物体对齐工具 (迁移自 POPOTI Align Helper，快捷键 Alt+D)
# ==============================================================================

_ALIGN_ICONS_B64 = {
    'Align_Left_Up': 'iVBORw0KGgoAAAANSUhEUgAAAP8AAAD/CAMAAAAJ1vD4AAAAGXRFWHRTb2Z0d2FyZQBBZG9iZSBJbWFnZVJlYWR5ccllPAAAA3RpVFh0WE1MOmNvbS5hZG9iZS54bXAAAAAAADw/eHBhY2tldCBiZWdpbj0i77u/IiBpZD0iVzVNME1wQ2VoaUh6cmVTek5UY3prYzlkIj8+IDx4OnhtcG1ldGEgeG1sbnM6eD0iYWRvYmU6bnM6bWV0YS8iIHg6eG1wdGs9IkFkb2JlIFhNUCBDb3JlIDcuMS1jMDAwIDc5LmRhYmFjYmIsIDIwMjEvMDQvMTQtMDA6Mzk6NDQgICAgICAgICI+IDxyZGY6UkRGIHhtbG5zOnJkZj0iaHR0cDovL3d3dy53My5vcmcvMTk5OS8wMi8yMi1yZGYtc3ludGF4LW5zIyI+IDxyZGY6RGVzY3JpcHRpb24gcmRmOmFib3V0PSIiIHhtbG5zOnhtcE1NPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvbW0vIiB4bWxuczpzdFJlZj0iaHR0cDovL25zLmFkb2JlLmNvbS94YXAvMS4wL3NUeXBlL1Jlc291cmNlUmVmIyIgeG1sbnM6eG1wPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvIiB4bXBNTTpPcmlnaW5hbERvY3VtZW50SUQ9InhtcC5kaWQ6YWY5ZGRhZGUtMDM3ZC0xZDRkLTlmNjctNDlhNzhiMWEyMTM1IiB4bXBNTTpEb2N1bWVudElEPSJ4bXAuZGlkOkM0NDdENTAyQkQyRTExRUM5RUU3QjM4RkMwQUY4MDk2IiB4bXBNTTpJbnN0YW5jZUlEPSJ4bXAuaWlkOkM0NDdENTAxQkQyRTExRUM5RUU3QjM4RkMwQUY4MDk2IiB4bXA6Q3JlYXRvclRvb2w9IkFkb2JlIFBob3Rvc2hvcCAyMy4wIChXaW5kb3dzKSI+IDx4bXBNTTpEZXJpdmVkRnJvbSBzdFJlZjppbnN0YW5jZUlEPSJ4bXAuaWlkOmMwMDA5NTU5LTVkOTItMWM0Ni1hZmI2LWNjZDAwZDU3YWRhNiIgc3RSZWY6ZG9jdW1lbnRJRD0ieG1wLmRpZDphZjlkZGFkZS0wMzdkLTFkNGQtOWY2Ny00OWE3OGIxYTIxMzUiLz4gPC9yZGY6RGVzY3JpcHRpb24+IDwvcmRmOlJERj4gPC94OnhtcG1ldGE+IDw/eHBhY2tldCBlbmQ9InIiPz6dI4INAAAACVBMVEX////+//7////9qlE+AAAAA3RSTlP//wDXyg1BAAACLElEQVR42uzdQZLaQAwFUMn3P3QqmYQwUzAxTXAZ/feXbPAzLpCM1V1bdoqfn5+fn5+fn5+fn5+fP9VfPTS1yz+Wf+ME3PL34PDz8/Pz8/Pz8/Pz84f4w/u/ff3/Py+a4fd/+Pn5+d/NXwO+/2sdUy/7/T/yI1zHvK7+O/IKXse8v7862l8d7a+O9ldH+6uz/Z3tr2x/dbS/OtpfHe2vjvZXR/uro/3V2f7O9ne2v9L918nufzd+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fv6X+qui/beWU8jx/zzaYP+vg831fxxrrP/32Eaq/8/USqj/MrST6f87sxTpv3o90P9pYC3P/3ler+6UxVeZ5f8yrngZ2tv/fm/tX9gYY5J/ZV+QQf6lbVHm+Nd2hRnj/45fd+P+Fz//gj9w/ct6sNaobZb/2fDzn6z+qTn+tfKvxvi7X13/8vPz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/N7/sPzP57/4ufn5+fn5+f/j/7ancVmoZ9aUeeE9e+h/dIZ+58jO4ZT9r8HXgD8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/PwT/AtLpo7yLyyZOsu/dM74+fn5+fn5+fn5+fn5+fn5+fn33l3kfzp1Vv82kv/I/OMTU517s23n9c9M7fgfocL8u3Y5nuwPCj8/Pz8/Pz8/Pz8/Pz8/Pz//7PwQYABQRpW0r7jtlAAAAABJRU5ErkJggg==',
    'Align_Up': 'iVBORw0KGgoAAAANSUhEUgAAAP8AAAD/CAMAAAAJ1vD4AAAAGXRFWHRTb2Z0d2FyZQBBZG9iZSBJbWFnZVJlYWR5ccllPAAAA3RpVFh0WE1MOmNvbS5hZG9iZS54bXAAAAAAADw/eHBhY2tldCBiZWdpbj0i77u/IiBpZD0iVzVNME1wQ2VoaUh6cmVTek5UY3prYzlkIj8+IDx4OnhtcG1ldGEgeG1sbnM6eD0iYWRvYmU6bnM6bWV0YS8iIHg6eG1wdGs9IkFkb2JlIFhNUCBDb3JlIDcuMS1jMDAwIDc5LmRhYmFjYmIsIDIwMjEvMDQvMTQtMDA6Mzk6NDQgICAgICAgICI+IDxyZGY6UkRGIHhtbG5zOnJkZj0iaHR0cDovL3d3dy53My5vcmcvMTk5OS8wMi8yMi1yZGYtc3ludGF4LW5zIyI+IDxyZGY6RGVzY3JpcHRpb24gcmRmOmFib3V0PSIiIHhtbG5zOnhtcE1NPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvbW0vIiB4bWxuczpzdFJlZj0iaHR0cDovL25zLmFkb2JlLmNvbS94YXAvMS4wL3NUeXBlL1Jlc291cmNlUmVmIyIgeG1sbnM6eG1wPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvIiB4bXBNTTpPcmlnaW5hbERvY3VtZW50SUQ9InhtcC5kaWQ6YWY5ZGRhZGUtMDM3ZC0xZDRkLTlmNjctNDlhNzhiMWEyMTM1IiB4bXBNTTpEb2N1bWVudElEPSJ4bXAuZGlkOkVGNDUxQkRGQkQyQzExRUM4N0JDOUYyMUE0OTM5N0U0IiB4bXBNTTpJbnN0YW5jZUlEPSJ4bXAuaWlkOkVGNDUxQkRFQkQyQzExRUM4N0JDOUYyMUE0OTM5N0U0IiB4bXA6Q3JlYXRvclRvb2w9IkFkb2JlIFBob3Rvc2hvcCAyMy4wIChXaW5kb3dzKSI+IDx4bXBNTTpEZXJpdmVkRnJvbSBzdFJlZjppbnN0YW5jZUlEPSJ4bXAuaWlkOjQxOGMzNzcwLTgyZDgtM2Y0ZC05NzYxLWFkMGJmNDUwY2Y4NCIgc3RSZWY6ZG9jdW1lbnRJRD0ieG1wLmRpZDphZjlkZGFkZS0wMzdkLTFkNGQtOWY2Ny00OWE3OGIxYTIxMzUiLz4gPC9yZGY6RGVzY3JpcHRpb24+IDwvcmRmOlJERj4gPC94OnhtcG1ldGE+IDw/eHBhY2tldCBlbmQ9InIiPz6CkJa+AAAACVBMVEX////+//7////9qlE+AAAAA3RSTlP//wDXyg1BAAABaElEQVR42uzdMQ4DIQwEwL38/9F5QFKEyD5xZrakAMaVEUjkdXbCz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pzz/bn2to8pN/LP9rAT6HrsHh5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+c/y3/6/e/p9//ev/Dz8/Pz8/Pz81e0x+mdfn2l//zp3Va6Gv0qf+nps3T6xZX4+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5b/A3/3+2vb/5/7v9/b3h5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn53+WPxX8PNdfUYAV03b+u8vNz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pzz8obwEGANKumzJWVfKWAAAAAElFTkSuQmCC',
    'Align_Right_Up': 'iVBORw0KGgoAAAANSUhEUgAAAP8AAAD/CAMAAAAJ1vD4AAAAGXRFWHRTb2Z0d2FyZQBBZG9iZSBJbWFnZVJlYWR5ccllPAAAA3RpVFh0WE1MOmNvbS5hZG9iZS54bXAAAAAAADw/eHBhY2tldCBiZWdpbj0i77u/IiBpZD0iVzVNME1wQ2VoaUh6cmVTek5UY3prYzlkIj8+IDx4OnhtcG1ldGEgeG1sbnM6eD0iYWRvYmU6bnM6bWV0YS8iIHg6eG1wdGs9IkFkb2JlIFhNUCBDb3JlIDcuMS1jMDAwIDc5LmRhYmFjYmIsIDIwMjEvMDQvMTQtMDA6Mzk6NDQgICAgICAgICI+IDxyZGY6UkRGIHhtbG5zOnJkZj0iaHR0cDovL3d3dy53My5vcmcvMTk5OS8wMi8yMi1yZGYtc3ludGF4LW5zIyI+IDxyZGY6RGVzY3JpcHRpb24gcmRmOmFib3V0PSIiIHhtbG5zOnhtcE1NPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvbW0vIiB4bWxuczpzdFJlZj0iaHR0cDovL25zLmFkb2JlLmNvbS94YXAvMS4wL3NUeXBlL1Jlc291cmNlUmVmIyIgeG1sbnM6eG1wPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvIiB4bXBNTTpPcmlnaW5hbERvY3VtZW50SUQ9InhtcC5kaWQ6YWY5ZGRhZGUtMDM3ZC0xZDRkLTlmNjctNDlhNzhiMWEyMTM1IiB4bXBNTTpEb2N1bWVudElEPSJ4bXAuZGlkOkQ3MEVBQTBCQkQyRTExRUNCRUYzQjFERUQ4MjY3NTFDIiB4bXBNTTpJbnN0YW5jZUlEPSJ4bXAuaWlkOkQ3MEVBQTBBQkQyRTExRUNCRUYzQjFERUQ4MjY3NTFDIiB4bXA6Q3JlYXRvclRvb2w9IkFkb2JlIFBob3Rvc2hvcCAyMy4wIChXaW5kb3dzKSI+IDx4bXBNTTpEZXJpdmVkRnJvbSBzdFJlZjppbnN0YW5jZUlEPSJ4bXAuaWlkOmMwMDA5NTU5LTVkOTItMWM0Ni1hZmI2LWNjZDAwZDU3YWRhNiIgc3RSZWY6ZG9jdW1lbnRJRD0ieG1wLmRpZDphZjlkZGFkZS0wMzdkLTFkNGQtOWY2Ny00OWE3OGIxYTIxMzUiLz4gPC9yZGY6RGVzY3JpcHRpb24+IDwvcmRmOlJERj4gPC94OnhtcG1ldGE+IDw/eHBhY2tldCBlbmQ9InIiPz6RONB5AAAACVBMVEX////+//7////9qlE+AAAAA3RSTlP//wDXyg1BAAACKklEQVR42uzd0ZKCMAwF0MT//+h9ctdxkZVuUdOcPDqMeC4CLZNqXHpX8PPz8/Pz8/Pz8/Pz8/N39UcuWvGUf1n+RgBb/ly4+Pn5+fn5+fn5+fn5m8z/svf8/0n/OsXPzz/ij6GLYBy7jMbZh2HUP3wHiGPvcd08YxF/HhxGfW8bH+Wf8YT5mP+cAAr5Twmgkv+MAEr5Twigln9+AMX82d2f3f3R3D85gHr+uQEU9E8NoKJ/ZgAl/RMDqOmfF0BRf3b3Z3d/NPTHbZn/83c7//n5+Tv6g5+fn5+fn5+fn5+fn7+RP/j5+Uv7k5+fn5+fn7+x/8j6nxX9R9Z/XVb0f0Dx8/Mf9wc/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/P/9b/Hu/FdHCv7PPJv6HnSNd/BnN/Q8C6OPfDqCRP6O5fyuAVv6NAHr5f++8m//+K9DOfxdAAX/8u/JxAAX8Obuiuf82gFH/ZUr6b/LvrcF81h+V/T8fYtg/GMDACoY8M4Bx/xrFz8/Pz8//sf7off+PEwdAFfynDACTn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn/911b3/o3v/z0vPLX5+fn5+fn5+fn5+fv73zdXrzP/L8K8BTPZnoeLn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fnX6L/IzZf7dP/s/vnKA36v/4+oPz8/Pz8/Pz8/Pz8/Pz8/Pz8S9eXAAMA8YSVs7ZRwSIAAAAASUVORK5CYII=',
    'Align_Left': 'iVBORw0KGgoAAAANSUhEUgAAAP8AAAD/CAMAAAAJ1vD4AAAAGXRFWHRTb2Z0d2FyZQBBZG9iZSBJbWFnZVJlYWR5ccllPAAAA3RpVFh0WE1MOmNvbS5hZG9iZS54bXAAAAAAADw/eHBhY2tldCBiZWdpbj0i77u/IiBpZD0iVzVNME1wQ2VoaUh6cmVTek5UY3prYzlkIj8+IDx4OnhtcG1ldGEgeG1sbnM6eD0iYWRvYmU6bnM6bWV0YS8iIHg6eG1wdGs9IkFkb2JlIFhNUCBDb3JlIDcuMS1jMDAwIDc5LmRhYmFjYmIsIDIwMjEvMDQvMTQtMDA6Mzk6NDQgICAgICAgICI+IDxyZGY6UkRGIHhtbG5zOnJkZj0iaHR0cDovL3d3dy53My5vcmcvMTk5OS8wMi8yMi1yZGYtc3ludGF4LW5zIyI+IDxyZGY6RGVzY3JpcHRpb24gcmRmOmFib3V0PSIiIHhtbG5zOnhtcE1NPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvbW0vIiB4bWxuczpzdFJlZj0iaHR0cDovL25zLmFkb2JlLmNvbS94YXAvMS4wL3NUeXBlL1Jlc291cmNlUmVmIyIgeG1sbnM6eG1wPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvIiB4bXBNTTpPcmlnaW5hbERvY3VtZW50SUQ9InhtcC5kaWQ6YWY5ZGRhZGUtMDM3ZC0xZDRkLTlmNjctNDlhNzhiMWEyMTM1IiB4bXBNTTpEb2N1bWVudElEPSJ4bXAuZGlkOjlBMDk5RDE0QkQyQzExRUM4MTEzRTU2MTU5NjI1Njg5IiB4bXBNTTpJbnN0YW5jZUlEPSJ4bXAuaWlkOjlBMDk5RDEzQkQyQzExRUM4MTEzRTU2MTU5NjI1Njg5IiB4bXA6Q3JlYXRvclRvb2w9IkFkb2JlIFBob3Rvc2hvcCAyMy4wIChXaW5kb3dzKSI+IDx4bXBNTTpEZXJpdmVkRnJvbSBzdFJlZjppbnN0YW5jZUlEPSJ4bXAuaWlkOjQxOGMzNzcwLTgyZDgtM2Y0ZC05NzYxLWFkMGJmNDUwY2Y4NCIgc3RSZWY6ZG9jdW1lbnRJRD0ieG1wLmRpZDphZjlkZGFkZS0wMzdkLTFkNGQtOWY2Ny00OWE3OGIxYTIxMzUiLz4gPC9yZGY6RGVzY3JpcHRpb24+IDwvcmRmOlJERj4gPC94OnhtcG1ldGE+IDw/eHBhY2tldCBlbmQ9InIiPz6KunTZAAAABlBMVEX+//7///8mnEGsAAAAAnRSTlP/AOW3MEoAAAFASURBVHja7NyxEQAwCAMxs//S2SBljoB+A7nmSO0u/Pz8/Pz8/Pz8/Pz8/Pz8/Kv9uTfdn4wfgJ+fn5+fn5+fn5+fn5+fn5+fn5+fn//qT9ue+JM/B+Dn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn55/g3/7/5Nf4+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+ev1/VM7f6ujLn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn7+9wNUO/+n8fPz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz86/w13h+TTDw8/Pz8/Pz8/Pz8/Pz8/Pz3zoCDABInJ06bXqzVwAAAABJRU5ErkJggg==',
    'Align_Center': 'iVBORw0KGgoAAAANSUhEUgAAAP8AAAD/CAMAAAAJ1vD4AAAAGXRFWHRTb2Z0d2FyZQBBZG9iZSBJbWFnZVJlYWR5ccllPAAAA3RpVFh0WE1MOmNvbS5hZG9iZS54bXAAAAAAADw/eHBhY2tldCBiZWdpbj0i77u/IiBpZD0iVzVNME1wQ2VoaUh6cmVTek5UY3prYzlkIj8+IDx4OnhtcG1ldGEgeG1sbnM6eD0iYWRvYmU6bnM6bWV0YS8iIHg6eG1wdGs9IkFkb2JlIFhNUCBDb3JlIDcuMS1jMDAwIDc5LmRhYmFjYmIsIDIwMjEvMDQvMTQtMDA6Mzk6NDQgICAgICAgICI+IDxyZGY6UkRGIHhtbG5zOnJkZj0iaHR0cDovL3d3dy53My5vcmcvMTk5OS8wMi8yMi1yZGYtc3ludGF4LW5zIyI+IDxyZGY6RGVzY3JpcHRpb24gcmRmOmFib3V0PSIiIHhtbG5zOnhtcE1NPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvbW0vIiB4bWxuczpzdFJlZj0iaHR0cDovL25zLmFkb2JlLmNvbS94YXAvMS4wL3NUeXBlL1Jlc291cmNlUmVmIyIgeG1sbnM6eG1wPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvIiB4bXBNTTpPcmlnaW5hbERvY3VtZW50SUQ9InhtcC5kaWQ6YWY5ZGRhZGUtMDM3ZC0xZDRkLTlmNjctNDlhNzhiMWEyMTM1IiB4bXBNTTpEb2N1bWVudElEPSJ4bXAuZGlkOkE3MzRFOTk0QkQyRDExRUM5NjYxRTA2MDIxOEEzNTcxIiB4bXBNTTpJbnN0YW5jZUlEPSJ4bXAuaWlkOkE3MzRFOTkzQkQyRDExRUM5NjYxRTA2MDIxOEEzNTcxIiB4bXA6Q3JlYXRvclRvb2w9IkFkb2JlIFBob3Rvc2hvcCAyMy4wIChXaW5kb3dzKSI+IDx4bXBNTTpEZXJpdmVkRnJvbSBzdFJlZjppbnN0YW5jZUlEPSJ4bXAuaWlkOjA5ODA3YTgxLTk5NGItNjI0MS1hZjE4LWFkMWM5ZTBlYjYyZCIgc3RSZWY6ZG9jdW1lbnRJRD0ieG1wLmRpZDphZjlkZGFkZS0wMzdkLTFkNGQtOWY2Ny00OWE3OGIxYTIxMzUiLz4gPC9yZGY6RGVzY3JpcHRpb24+IDwvcmRmOlJERj4gPC94OnhtcG1ldGE+IDw/eHBhY2tldCBlbmQ9InIiPz5SQ1zSAAAACVBMVEX////+//7////9qlE+AAAAA3RSTlP//wDXyg1BAAABU0lEQVR42uzcyxGAIAxAwWD/RduCho9g9jUAm+HGTOKqXfDz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz81fyR8sV//Bn+SsGsMLf8vHz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/MP9kc7sRjlP5P/aAAx+QF/Gz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/P/9P/NX3X1Tff9LZ1AfcGT8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz//izOm/mDv708PYMHllvg3jp+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn3+nbgEGACfTuu+MI0f6AAAAAElFTkSuQmCC',
    'Align_Right': 'iVBORw0KGgoAAAANSUhEUgAAAP8AAAD/CAMAAAAJ1vD4AAAAGXRFWHRTb2Z0d2FyZQBBZG9iZSBJbWFnZVJlYWR5ccllPAAAA3RpVFh0WE1MOmNvbS5hZG9iZS54bXAAAAAAADw/eHBhY2tldCBiZWdpbj0i77u/IiBpZD0iVzVNME1wQ2VoaUh6cmVTek5UY3prYzlkIj8+IDx4OnhtcG1ldGEgeG1sbnM6eD0iYWRvYmU6bnM6bWV0YS8iIHg6eG1wdGs9IkFkb2JlIFhNUCBDb3JlIDcuMS1jMDAwIDc5LmRhYmFjYmIsIDIwMjEvMDQvMTQtMDA6Mzk6NDQgICAgICAgICI+IDxyZGY6UkRGIHhtbG5zOnJkZj0iaHR0cDovL3d3dy53My5vcmcvMTk5OS8wMi8yMi1yZGYtc3ludGF4LW5zIyI+IDxyZGY6RGVzY3JpcHRpb24gcmRmOmFib3V0PSIiIHhtbG5zOnhtcE1NPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvbW0vIiB4bWxuczpzdFJlZj0iaHR0cDovL25zLmFkb2JlLmNvbS94YXAvMS4wL3NUeXBlL1Jlc291cmNlUmVmIyIgeG1sbnM6eG1wPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvIiB4bXBNTTpPcmlnaW5hbERvY3VtZW50SUQ9InhtcC5kaWQ6YWY5ZGRhZGUtMDM3ZC0xZDRkLTlmNjctNDlhNzhiMWEyMTM1IiB4bXBNTTpEb2N1bWVudElEPSJ4bXAuZGlkOkZBRjQ5NzcwQkQyQzExRUM4MTFBQjU1MTZDRUVDMDRDIiB4bXBNTTpJbnN0YW5jZUlEPSJ4bXAuaWlkOkZBRjQ5NzZGQkQyQzExRUM4MTFBQjU1MTZDRUVDMDRDIiB4bXA6Q3JlYXRvclRvb2w9IkFkb2JlIFBob3Rvc2hvcCAyMy4wIChXaW5kb3dzKSI+IDx4bXBNTTpEZXJpdmVkRnJvbSBzdFJlZjppbnN0YW5jZUlEPSJ4bXAuaWlkOjQxOGMzNzcwLTgyZDgtM2Y0ZC05NzYxLWFkMGJmNDUwY2Y4NCIgc3RSZWY6ZG9jdW1lbnRJRD0ieG1wLmRpZDphZjlkZGFkZS0wMzdkLTFkNGQtOWY2Ny00OWE3OGIxYTIxMzUiLz4gPC9yZGY6RGVzY3JpcHRpb24+IDwvcmRmOlJERj4gPC94OnhtcG1ldGE+IDw/eHBhY2tldCBlbmQ9InIiPz7BYgyKAAAACVBMVEX////+//7////9qlE+AAAAA3RSTlP//wDXyg1BAAABX0lEQVR42uzcOxLDMAhAQfD9D506MxkrbgiBfa2qpdQvrt0FPz8/Pz8/Pz8/Pz8/Pz8/P39/Q94V0/33/MMABvjzFD8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/P/+zIguLdv5S/tsAevizOH5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+/m/a/v5v+/vP38XPz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/P/3k1m1Zz/6ktv+j+WzaOn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+ff4N/+/8X2/8/+Y/4+fn5+fn5+fn5+fn5+fn5+fn5+fln+uPBXvlE/2EAhxOOa3f8/Pz8/Pz8/Pz8/Pz8/PzzewkwAIaQmzL/O2zMAAAAAElFTkSuQmCC',
    'Align_Left_Down': 'iVBORw0KGgoAAAANSUhEUgAAAP8AAAD/CAMAAAAJ1vD4AAAAGXRFWHRTb2Z0d2FyZQBBZG9iZSBJbWFnZVJlYWR5ccllPAAAA3RpVFh0WE1MOmNvbS5hZG9iZS54bXAAAAAAADw/eHBhY2tldCBiZWdpbj0i77u/IiBpZD0iVzVNME1wQ2VoaUh6cmVTek5UY3prYzlkIj8+IDx4OnhtcG1ldGEgeG1sbnM6eD0iYWRvYmU6bnM6bWV0YS8iIHg6eG1wdGs9IkFkb2JlIFhNUCBDb3JlIDcuMS1jMDAwIDc5LmRhYmFjYmIsIDIwMjEvMDQvMTQtMDA6Mzk6NDQgICAgICAgICI+IDxyZGY6UkRGIHhtbG5zOnJkZj0iaHR0cDovL3d3dy53My5vcmcvMTk5OS8wMi8yMi1yZGYtc3ludGF4LW5zIyI+IDxyZGY6RGVzY3JpcHRpb24gcmRmOmFib3V0PSIiIHhtbG5zOnhtcE1NPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvbW0vIiB4bWxuczpzdFJlZj0iaHR0cDovL25zLmFkb2JlLmNvbS94YXAvMS4wL3NUeXBlL1Jlc291cmNlUmVmIyIgeG1sbnM6eG1wPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvIiB4bXBNTTpPcmlnaW5hbERvY3VtZW50SUQ9InhtcC5kaWQ6YWY5ZGRhZGUtMDM3ZC0xZDRkLTlmNjctNDlhNzhiMWEyMTM1IiB4bXBNTTpEb2N1bWVudElEPSJ4bXAuZGlkOkY2ODlEQTBBQkQyRTExRUNCQzIwODM0RERGRjQzOTNDIiB4bXBNTTpJbnN0YW5jZUlEPSJ4bXAuaWlkOkY2ODlEQTA5QkQyRTExRUNCQzIwODM0RERGRjQzOTNDIiB4bXA6Q3JlYXRvclRvb2w9IkFkb2JlIFBob3Rvc2hvcCAyMy4wIChXaW5kb3dzKSI+IDx4bXBNTTpEZXJpdmVkRnJvbSBzdFJlZjppbnN0YW5jZUlEPSJ4bXAuaWlkOmMwMDA5NTU5LTVkOTItMWM0Ni1hZmI2LWNjZDAwZDU3YWRhNiIgc3RSZWY6ZG9jdW1lbnRJRD0ieG1wLmRpZDphZjlkZGFkZS0wMzdkLTFkNGQtOWY2Ny00OWE3OGIxYTIxMzUiLz4gPC9yZGY6RGVzY3JpcHRpb24+IDwvcmRmOlJERj4gPC94OnhtcG1ldGE+IDw/eHBhY2tldCBlbmQ9InIiPz7rBJK+AAAACVBMVEX////+//7////9qlE+AAAAA3RSTlP//wDXyg1BAAACKElEQVR42uzd4W6CMBQG0Avv/9DbdG6oaESUSr9zfyJper7U0JICNWZX8fPz8/Pz8/Pz8/Pz8/On+muYVs0e/eCqlf6abW83/EUBzJ161d780Q8ufn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fv655tL3f+Ts/1kxnLrY/8XPz8/Pz8/Pz8/Pz5/ur7ZL1db+ar1Wb+xvfauKn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn3+tP33/R/r+ny6Ln5+fn38//nrhpbb5868b6W8F0Hj+s6V/WD3+6xP8r51sLvv/V7j/DQHsy38ZQK2unflvfBtlw2rsPw8g0H/2e6R/MgQy/f8BhPr/Akj1nwKI9f8GkOs/BhDsPwSQ7P85Mds/Vri/RfHz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz39nHwM/Pz7+pv5ZuK68e/fUwfxpAf/5lfefn5+fn50/0Fz8//77Xf/z8/Pz8/Pz8/Pz8/PxB/oGfnz/RX/z8Yf6z174l+m+1mzL+0/1jur/C/Zd9z7v+Vbj/vPeJ858K90/7nzn/rXD/mO4f0/0V7j8ZrP9T/UdFsP/AeMr//AbYz3r+sZ71Vx/+b8cCUI0rA6jV3795fQCPg972nlnff+Ln57/r76Yq3H8dQJh/4Ofn5+fn5+fn5+fnH9feX+xo/ddvAI+t/5OKn5+fn5+fn5+fn5+fn5+fn7/v+hJgAHPTlbX0v/w+AAAAAElFTkSuQmCC',
    'Align_Down': 'iVBORw0KGgoAAAANSUhEUgAAAP8AAAD/CAMAAAAJ1vD4AAAAGXRFWHRTb2Z0d2FyZQBBZG9iZSBJbWFnZVJlYWR5ccllPAAAA3RpVFh0WE1MOmNvbS5hZG9iZS54bXAAAAAAADw/eHBhY2tldCBiZWdpbj0i77u/IiBpZD0iVzVNME1wQ2VoaUh6cmVTek5UY3prYzlkIj8+IDx4OnhtcG1ldGEgeG1sbnM6eD0iYWRvYmU6bnM6bWV0YS8iIHg6eG1wdGs9IkFkb2JlIFhNUCBDb3JlIDcuMS1jMDAwIDc5LmRhYmFjYmIsIDIwMjEvMDQvMTQtMDA6Mzk6NDQgICAgICAgICI+IDxyZGY6UkRGIHhtbG5zOnJkZj0iaHR0cDovL3d3dy53My5vcmcvMTk5OS8wMi8yMi1yZGYtc3ludGF4LW5zIyI+IDxyZGY6RGVzY3JpcHRpb24gcmRmOmFib3V0PSIiIHhtbG5zOnhtcE1NPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvbW0vIiB4bWxuczpzdFJlZj0iaHR0cDovL25zLmFkb2JlLmNvbS94YXAvMS4wL3NUeXBlL1Jlc291cmNlUmVmIyIgeG1sbnM6eG1wPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvIiB4bXBNTTpPcmlnaW5hbERvY3VtZW50SUQ9InhtcC5kaWQ6YWY5ZGRhZGUtMDM3ZC0xZDRkLTlmNjctNDlhNzhiMWEyMTM1IiB4bXBNTTpEb2N1bWVudElEPSJ4bXAuZGlkOjBEN0ExQjdEQkQyRDExRUM4NEE3ODIzQkZCQTZGRDdGIiB4bXBNTTpJbnN0YW5jZUlEPSJ4bXAuaWlkOjBEN0ExQjdDQkQyRDExRUM4NEE3ODIzQkZCQTZGRDdGIiB4bXA6Q3JlYXRvclRvb2w9IkFkb2JlIFBob3Rvc2hvcCAyMy4wIChXaW5kb3dzKSI+IDx4bXBNTTpEZXJpdmVkRnJvbSBzdFJlZjppbnN0YW5jZUlEPSJ4bXAuaWlkOjQxOGMzNzcwLTgyZDgtM2Y0ZC05NzYxLWFkMGJmNDUwY2Y4NCIgc3RSZWY6ZG9jdW1lbnRJRD0ieG1wLmRpZDphZjlkZGFkZS0wMzdkLTFkNGQtOWY2Ny00OWE3OGIxYTIxMzUiLz4gPC9yZGY6RGVzY3JpcHRpb24+IDwvcmRmOlJERj4gPC94OnhtcG1ldGE+IDw/eHBhY2tldCBlbmQ9InIiPz52cQwjAAAACVBMVEX////+//7////9qlE+AAAAA3RSTlP//wDXyg1BAAABZElEQVR42uzdUQrEIAwFwNfe/9B7gX6UNllsnHcBnYCgJGDOvRN+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+/j39OV4nH/YX8BcswP0NHSXh5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5x/ofzpqmxn+55PGGeH/5/Hi5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn7/Gngp/elTr/P6soQHpXav3/bmb4+fn5+fn5+flrLvorJrf8Y/mXBUjTO3fN8PPz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz7+Xfvf+7e//f/As/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8//1fzE2AAqMObMrXSc6kAAAAASUVORK5CYII=',
    'Align_Right_Down': 'iVBORw0KGgoAAAANSUhEUgAAAP8AAAD/CAMAAAAJ1vD4AAAAGXRFWHRTb2Z0d2FyZQBBZG9iZSBJbWFnZVJlYWR5ccllPAAAA3RpVFh0WE1MOmNvbS5hZG9iZS54bXAAAAAAADw/eHBhY2tldCBiZWdpbj0i77u/IiBpZD0iVzVNME1wQ2VoaUh6cmVTek5UY3prYzlkIj8+IDx4OnhtcG1ldGEgeG1sbnM6eD0iYWRvYmU6bnM6bWV0YS8iIHg6eG1wdGs9IkFkb2JlIFhNUCBDb3JlIDcuMS1jMDAwIDc5LmRhYmFjYmIsIDIwMjEvMDQvMTQtMDA6Mzk6NDQgICAgICAgICI+IDxyZGY6UkRGIHhtbG5zOnJkZj0iaHR0cDovL3d3dy53My5vcmcvMTk5OS8wMi8yMi1yZGYtc3ludGF4LW5zIyI+IDxyZGY6RGVzY3JpcHRpb24gcmRmOmFib3V0PSIiIHhtbG5zOnhtcE1NPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvbW0vIiB4bWxuczpzdFJlZj0iaHR0cDovL25zLmFkb2JlLmNvbS94YXAvMS4wL3NUeXBlL1Jlc291cmNlUmVmIyIgeG1sbnM6eG1wPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvIiB4bXBNTTpPcmlnaW5hbERvY3VtZW50SUQ9InhtcC5kaWQ6YWY5ZGRhZGUtMDM3ZC0xZDRkLTlmNjctNDlhNzhiMWEyMTM1IiB4bXBNTTpEb2N1bWVudElEPSJ4bXAuZGlkOkU2N0Y4NUZCQkQyRTExRUNBQkM2RjZFNUNCRTQ1NjdDIiB4bXBNTTpJbnN0YW5jZUlEPSJ4bXAuaWlkOkU2N0Y4NUZBQkQyRTExRUNBQkM2RjZFNUNCRTQ1NjdDIiB4bXA6Q3JlYXRvclRvb2w9IkFkb2JlIFBob3Rvc2hvcCAyMy4wIChXaW5kb3dzKSI+IDx4bXBNTTpEZXJpdmVkRnJvbSBzdFJlZjppbnN0YW5jZUlEPSJ4bXAuaWlkOmMwMDA5NTU5LTVkOTItMWM0Ni1hZmI2LWNjZDAwZDU3YWRhNiIgc3RSZWY6ZG9jdW1lbnRJRD0ieG1wLmRpZDphZjlkZGFkZS0wMzdkLTFkNGQtOWY2Ny00OWE3OGIxYTIxMzUiLz4gPC9yZGY6RGVzY3JpcHRpb24+IDwvcmRmOlJERj4gPC94OnhtcG1ldGE+IDw/eHBhY2tldCBlbmQ9InIiPz5w4KPsAAAACVBMVEX////+//7////9qlE+AAAAA3RSTlP//wDXyg1BAAACHklEQVR42uzdwXaCQAwF0JD//+huurDVtoAyjcl9exZXZUhyZjBydoKfn5+fn5+fn5+fn5+fn//9fdttYpr/K//BB9Dcv31PCX/sznYyEXX9p1GHUta/hv95pxf0b/zrbgB+fn5+fn5+fn5+fn5+fn5+fv4zI8ro7N8zoY3G/gPzdX5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+/qH++ue/rvXnQn5J/zOnOvfmR0oB/79utuLn5+fn5+fnfwt/tKr/F3VM0cb/RAPMz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz2//h/0/9n/xv9J/8/Ps4z/wytSO/iOvTO3oP3IJP/9B/5k/CIw2/vPl31x/5Gh/5Gh/5CT/3TIYvdb/hyd7fym/YtzzP37gT/RPrP/i4Zc/0B852h852h852h852r+L0tcfOdo/ev4TYf7Fz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz3+p/88zXb39t5nuz9n+nO2P2f7I0f7I0f6ry4Di/suroNr+64vA0v4FNXBpf87252x/zPavaYD1/zX9i/hV/av4Rf3L+DX96/gl33+5kH/OfwSz/5qV7Of8VTHL/H3Cz8/P/+r1/23zqud/Z//Gz8/Pz8/Pz8/Pz8+v/3v3xOz+/17bfP7zZ/j5+fn5+fn5+fn5+fn5+fn5e+dDgAEAEwyVtxrXzZoAAAAASUVORK5CYII=',
    'Align_Center_X': 'iVBORw0KGgoAAAANSUhEUgAAAP8AAAD/CAMAAAAJ1vD4AAAAGXRFWHRTb2Z0d2FyZQBBZG9iZSBJbWFnZVJlYWR5ccllPAAAA3RpVFh0WE1MOmNvbS5hZG9iZS54bXAAAAAAADw/eHBhY2tldCBiZWdpbj0i77u/IiBpZD0iVzVNME1wQ2VoaUh6cmVTek5UY3prYzlkIj8+IDx4OnhtcG1ldGEgeG1sbnM6eD0iYWRvYmU6bnM6bWV0YS8iIHg6eG1wdGs9IkFkb2JlIFhNUCBDb3JlIDcuMS1jMDAwIDc5LmRhYmFjYmIsIDIwMjEvMDQvMTQtMDA6Mzk6NDQgICAgICAgICI+IDxyZGY6UkRGIHhtbG5zOnJkZj0iaHR0cDovL3d3dy53My5vcmcvMTk5OS8wMi8yMi1yZGYtc3ludGF4LW5zIyI+IDxyZGY6RGVzY3JpcHRpb24gcmRmOmFib3V0PSIiIHhtbG5zOnhtcE1NPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvbW0vIiB4bWxuczpzdFJlZj0iaHR0cDovL25zLmFkb2JlLmNvbS94YXAvMS4wL3NUeXBlL1Jlc291cmNlUmVmIyIgeG1sbnM6eG1wPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvIiB4bXBNTTpPcmlnaW5hbERvY3VtZW50SUQ9InhtcC5kaWQ6YWY5ZGRhZGUtMDM3ZC0xZDRkLTlmNjctNDlhNzhiMWEyMTM1IiB4bXBNTTpEb2N1bWVudElEPSJ4bXAuZGlkOjg3MUFDNEVGQkQyRDExRUM4MUQwOTI5RTZCRkU5NTEyIiB4bXBNTTpJbnN0YW5jZUlEPSJ4bXAuaWlkOjg3MUFDNEVFQkQyRDExRUM4MUQwOTI5RTZCRkU5NTEyIiB4bXA6Q3JlYXRvclRvb2w9IkFkb2JlIFBob3Rvc2hvcCAyMy4wIChXaW5kb3dzKSI+IDx4bXBNTTpEZXJpdmVkRnJvbSBzdFJlZjppbnN0YW5jZUlEPSJ4bXAuaWlkOjc5MGE5YzQyLTY3NjktMzY0Zi04MzY3LWY4MmE2OTIyZmIzYyIgc3RSZWY6ZG9jdW1lbnRJRD0ieG1wLmRpZDphZjlkZGFkZS0wMzdkLTFkNGQtOWY2Ny00OWE3OGIxYTIxMzUiLz4gPC9yZGY6RGVzY3JpcHRpb24+IDwvcmRmOlJERj4gPC94OnhtcG1ldGE+IDw/eHBhY2tldCBlbmQ9InIiPz4SzqjFAAAACVBMVEX////+//7////9qlE+AAAAA3RSTlP//wDXyg1BAAABZ0lEQVR42uzZQQ7DIAwEwCX/f3SlnCs1oSQyMHsHeSw4GHLsnfDz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pv5U/7O5nYP4BfqAH3C2lDws/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8+/o7/3nyVr+Pu/mbKE/6W7xc/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/PP4s/bdHkkn9Z/rcG5KkDXjP8/Pz8/Pz8/Pz8/PzmP/O/9x9+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn7+H4V1b50l/N0NuCeq638n/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/PznihH8zOsf0YAy/KNOJfz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/D35CDAAJWOkvg8s5tcAAAAASUVORK5CYII=',
    'Align_Center_Y': 'iVBORw0KGgoAAAANSUhEUgAAAP8AAAD/CAMAAAAJ1vD4AAAAGXRFWHRTb2Z0d2FyZQBBZG9iZSBJbWFnZVJlYWR5ccllPAAAA3RpVFh0WE1MOmNvbS5hZG9iZS54bXAAAAAAADw/eHBhY2tldCBiZWdpbj0i77u/IiBpZD0iVzVNME1wQ2VoaUh6cmVTek5UY3prYzlkIj8+IDx4OnhtcG1ldGEgeG1sbnM6eD0iYWRvYmU6bnM6bWV0YS8iIHg6eG1wdGs9IkFkb2JlIFhNUCBDb3JlIDcuMS1jMDAwIDc5LmRhYmFjYmIsIDIwMjEvMDQvMTQtMDA6Mzk6NDQgICAgICAgICI+IDxyZGY6UkRGIHhtbG5zOnJkZj0iaHR0cDovL3d3dy53My5vcmcvMTk5OS8wMi8yMi1yZGYtc3ludGF4LW5zIyI+IDxyZGY6RGVzY3JpcHRpb24gcmRmOmFib3V0PSIiIHhtbG5zOnhtcE1NPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvbW0vIiB4bWxuczpzdFJlZj0iaHR0cDovL25zLmFkb2JlLmNvbS94YXAvMS4wL3NUeXBlL1Jlc291cmNlUmVmIyIgeG1sbnM6eG1wPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvIiB4bXBNTTpPcmlnaW5hbERvY3VtZW50SUQ9InhtcC5kaWQ6YWY5ZGRhZGUtMDM3ZC0xZDRkLTlmNjctNDlhNzhiMWEyMTM1IiB4bXBNTTpEb2N1bWVudElEPSJ4bXAuZGlkOjc2M0QzQjA3QkQyRDExRUM4NDAzOEMwRkRBNDczOTE4IiB4bXBNTTpJbnN0YW5jZUlEPSJ4bXAuaWlkOjc2M0QzQjA2QkQyRDExRUM4NDAzOEMwRkRBNDczOTE4IiB4bXA6Q3JlYXRvclRvb2w9IkFkb2JlIFBob3Rvc2hvcCAyMy4wIChXaW5kb3dzKSI+IDx4bXBNTTpEZXJpdmVkRnJvbSBzdFJlZjppbnN0YW5jZUlEPSJ4bXAuaWlkOjc5MGE5YzQyLTY3NjktMzY0Zi04MzY3LWY4MmE2OTIyZmIzYyIgc3RSZWY6ZG9jdW1lbnRJRD0ieG1wLmRpZDphZjlkZGFkZS0wMzdkLTFkNGQtOWY2Ny00OWE3OGIxYTIxMzUiLz4gPC9yZGY6RGVzY3JpcHRpb24+IDwvcmRmOlJERj4gPC94OnhtcG1ldGE+IDw/eHBhY2tldCBlbmQ9InIiPz7JSLaEAAAACVBMVEX////+//7////9qlE+AAAAA3RSTlP//wDXyg1BAAABbUlEQVR42uzcMQ7EIAwEQJP/P/rahOpEQA54tkdmLFMhiKt2gp+fn5+fn5+fn5+fn5+fn59/UeF2T1TzP/l5Dciq2/rw8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/N/wx8tO5Hpz+e/bUDMneKM8PPz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz96s/wM98/1f9/efEk5O0D35+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fv4i/mg7Jmb59+T/14AYmdVdws/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz3+Iv/r/F9X/P1mRkVldEX5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fv7XdUcuaw/ydw3I28ZVO/z8/Pz8/Pz8/Pz8/Pz8/OfnJ8AAjrSkvhtYl+AAAAAASUVORK5CYII=',
    'Align_Distribution_X': 'iVBORw0KGgoAAAANSUhEUgAAAP8AAAD/CAMAAAAJ1vD4AAAAGXRFWHRTb2Z0d2FyZQBBZG9iZSBJbWFnZVJlYWR5ccllPAAAA3RpVFh0WE1MOmNvbS5hZG9iZS54bXAAAAAAADw/eHBhY2tldCBiZWdpbj0i77u/IiBpZD0iVzVNME1wQ2VoaUh6cmVTek5UY3prYzlkIj8+IDx4OnhtcG1ldGEgeG1sbnM6eD0iYWRvYmU6bnM6bWV0YS8iIHg6eG1wdGs9IkFkb2JlIFhNUCBDb3JlIDcuMS1jMDAwIDc5LmRhYmFjYmIsIDIwMjEvMDQvMTQtMDA6Mzk6NDQgICAgICAgICI+IDxyZGY6UkRGIHhtbG5zOnJkZj0iaHR0cDovL3d3dy53My5vcmcvMTk5OS8wMi8yMi1yZGYtc3ludGF4LW5zIyI+IDxyZGY6RGVzY3JpcHRpb24gcmRmOmFib3V0PSIiIHhtbG5zOnhtcE1NPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvbW0vIiB4bWxuczpzdFJlZj0iaHR0cDovL25zLmFkb2JlLmNvbS94YXAvMS4wL3NUeXBlL1Jlc291cmNlUmVmIyIgeG1sbnM6eG1wPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvIiB4bXBNTTpPcmlnaW5hbERvY3VtZW50SUQ9InhtcC5kaWQ6YWY5ZGRhZGUtMDM3ZC0xZDRkLTlmNjctNDlhNzhiMWEyMTM1IiB4bXBNTTpEb2N1bWVudElEPSJ4bXAuZGlkOkVCMUU0RkNBQkQyRjExRUNBQTM3ODAxNzBCNzlFMUYyIiB4bXBNTTpJbnN0YW5jZUlEPSJ4bXAuaWlkOkVCMUU0RkM5QkQyRjExRUNBQTM3ODAxNzBCNzlFMUYyIiB4bXA6Q3JlYXRvclRvb2w9IkFkb2JlIFBob3Rvc2hvcCAyMy4wIChXaW5kb3dzKSI+IDx4bXBNTTpEZXJpdmVkRnJvbSBzdFJlZjppbnN0YW5jZUlEPSJ4bXAuaWlkOjA4MjNiOGE0LTNhM2MtNGY0OC1hZjc0LWQ3NWE5MTYyNTI5ZSIgc3RSZWY6ZG9jdW1lbnRJRD0ieG1wLmRpZDphZjlkZGFkZS0wMzdkLTFkNGQtOWY2Ny00OWE3OGIxYTIxMzUiLz4gPC9yZGY6RGVzY3JpcHRpb24+IDwvcmRmOlJERj4gPC94OnhtcG1ldGE+IDw/eHBhY2tldCBlbmQ9InIiPz6HWW0FAAAACVBMVEX////+//7////9qlE+AAAAA3RSTlP//wDXyg1BAAABYklEQVR42uzZMQ7DMAwDQDr/f3TXIkubyoHl9Lgb4nF1jv9O+Pn5+fn5+fn5+fn5+fn5+flPD8Z7GsxXK5TStQYDFAtd7T/OWe0vFuLn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn/+pcRjnZ2D+B/2mA1v4xJfz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/L38mcHPvv4ZA+TY2H9/+Pn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fl/8ufa7/T9KRZK7d5yfrVQA8Da9fj5+fn5+fn5+fn5+fn5+R+flwADAMq0tCZtUzAlAAAAAElFTkSuQmCC',
    'Align_Distribution_Y': 'iVBORw0KGgoAAAANSUhEUgAAAP8AAAD/CAMAAAAJ1vD4AAAAGXRFWHRTb2Z0d2FyZQBBZG9iZSBJbWFnZVJlYWR5ccllPAAAA3RpVFh0WE1MOmNvbS5hZG9iZS54bXAAAAAAADw/eHBhY2tldCBiZWdpbj0i77u/IiBpZD0iVzVNME1wQ2VoaUh6cmVTek5UY3prYzlkIj8+IDx4OnhtcG1ldGEgeG1sbnM6eD0iYWRvYmU6bnM6bWV0YS8iIHg6eG1wdGs9IkFkb2JlIFhNUCBDb3JlIDcuMS1jMDAwIDc5LmRhYmFjYmIsIDIwMjEvMDQvMTQtMDA6Mzk6NDQgICAgICAgICI+IDxyZGY6UkRGIHhtbG5zOnJkZj0iaHR0cDovL3d3dy53My5vcmcvMTk5OS8wMi8yMi1yZGYtc3ludGF4LW5zIyI+IDxyZGY6RGVzY3JpcHRpb24gcmRmOmFib3V0PSIiIHhtbG5zOnhtcE1NPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvbW0vIiB4bWxuczpzdFJlZj0iaHR0cDovL25zLmFkb2JlLmNvbS94YXAvMS4wL3NUeXBlL1Jlc291cmNlUmVmIyIgeG1sbnM6eG1wPSJodHRwOi8vbnMuYWRvYmUuY29tL3hhcC8xLjAvIiB4bXBNTTpPcmlnaW5hbERvY3VtZW50SUQ9InhtcC5kaWQ6YWY5ZGRhZGUtMDM3ZC0xZDRkLTlmNjctNDlhNzhiMWEyMTM1IiB4bXBNTTpEb2N1bWVudElEPSJ4bXAuZGlkOkYzNDdGRjUxQkQyRjExRUM5OUIxOTdGM0RGRTEyRjhDIiB4bXBNTTpJbnN0YW5jZUlEPSJ4bXAuaWlkOkYzNDdGRjUwQkQyRjExRUM5OUIxOTdGM0RGRTEyRjhDIiB4bXA6Q3JlYXRvclRvb2w9IkFkb2JlIFBob3Rvc2hvcCAyMy4wIChXaW5kb3dzKSI+IDx4bXBNTTpEZXJpdmVkRnJvbSBzdFJlZjppbnN0YW5jZUlEPSJ4bXAuaWlkOjA4MjNiOGE0LTNhM2MtNGY0OC1hZjc0LWQ3NWE5MTYyNTI5ZSIgc3RSZWY6ZG9jdW1lbnRJRD0ieG1wLmRpZDphZjlkZGFkZS0wMzdkLTFkNGQtOWY2Ny00OWE3OGIxYTIxMzUiLz4gPC9yZGY6RGVzY3JpcHRpb24+IDwvcmRmOlJERj4gPC94OnhtcG1ldGE+IDw/eHBhY2tldCBlbmQ9InIiPz6madoaAAAACVBMVEX////+//7////9qlE+AAAAA3RSTlP//wDXyg1BAAABUUlEQVR42uzcsQ3AMAgEQJz9h84CFCkSKTz3G5y7B4u6dqf4+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fnH+uuEph75Y/ndAzT+Exx+fn5+fn5+fn5+fn79T/83/+Hn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn51/nr0H73Q/8NWrB/b5/1P8Ofn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+/kD/9vsX2++fRIWfn5+fn5+fn5+fn5+fn5+fn5+fn5+fn5+fnz/bXyc09cgfy+8eoPGf4PDz8/Pz8/Pz8/Pz8+t/+r/5Dz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz//j3MLMADKtLQmt/KHmwAAAABJRU5ErkJggg==',
}

_align_previews = None
_align_icon_temp_dir = None
_align_keymaps = []


def _get_align_icon(name):
    global _align_previews
    if _align_previews is None:
        return 0
    item = _align_previews.get(name)
    return item.icon_id if item else 0


def _load_align_icons():
    global _align_previews, _align_icon_temp_dir
    _unload_align_icons()
    _align_previews = bpy.utils.previews.new()
    _align_icon_temp_dir = tempfile.mkdtemp(prefix="xelias_align_icons_")
    for name, b64_data in _ALIGN_ICONS_B64.items():
        path = os.path.join(_align_icon_temp_dir, f"{name}.png")
        with open(path, "wb") as f:
            f.write(base64.b64decode(b64_data))
        _align_previews.load(name, path, 'IMAGE')


def _unload_align_icons():
    global _align_previews, _align_icon_temp_dir
    if _align_previews is not None:
        try:
            bpy.utils.previews.remove(_align_previews)
        except Exception:
            try:
                _align_previews.clear()
            except Exception:
                pass
        _align_previews = None
    if _align_icon_temp_dir and os.path.isdir(_align_icon_temp_dir):
        shutil.rmtree(_align_icon_temp_dir, ignore_errors=True)
    _align_icon_temp_dir = None


_ALIGN_VALID_OBJ_TYPE = (
    'FONT', 'OBJECT', 'META', 'SURFACE',
    'CURVES', 'LATTICE', 'POINTCLOUD', 'GPENCIL', 'ARMATURE', 'MESH',
)
_ALIGN_AXIS = ('X', 'Y', 'Z')


def _align_orthogonal_views(context):
    from mathutils import Quaternion
    region_3d = context.space_data.region_3d
    v = 0.7071067690849304
    orthogonal_view_items = {
        Quaternion((v, v, -0.0, -0.0)).freeze(): (('X', '-X'), ('Z', '-Z')),
        Quaternion((0.0, -0.0, v, v)).freeze(): (('-X', 'X'), ('Z', '-Z')),
        Quaternion((0.5, 0.5, -0.5, -0.5)).freeze(): (('-Y', 'Y'), ('Z', '-Z')),
        Quaternion((0.5, 0.5, 0.5, 0.5)).freeze(): (('Y', '-Y'), ('Z', '-Z')),
        Quaternion((1.0, -0.0, -0.0, -0.0)).freeze(): (('X', '-X'), ('Y', '-Y')),
        Quaternion((0.0, 1.0, -0.0, -0.0)).freeze(): (('X', '-X'), ('-Y', 'Y')),
    }
    for key, value in orthogonal_view_items.items():
        if region_3d.view_rotation == key:
            return value
    return None


def _align_screen_relevant_direction_3d_axis(context):
    from bpy_extras.view3d_utils import location_3d_to_region_2d

    orthogonal = _align_orthogonal_views(context)
    if orthogonal:
        return orthogonal

    area = context.area
    region_3d = context.space_data.region_3d
    view_location = region_3d.view_location
    view_distance = region_3d.view_distance
    offset = view_distance * 0.2

    origin_2d = location_3d_to_region_2d(area, region_3d, view_location)
    if origin_2d is None:
        return (('X', '-X'), ('Z', '-Z'))

    data = {
        "x": {"angle": 360, "distance": 99999, "axis": ('X', '-X')},
        "y": {"angle": 360, "distance": 99999, "axis": ('Z', '-Z')},
    }

    for index, axis in enumerate(("X", "Y", "Z")):
        negative_axis = "-" + axis
        for pn in (True, False):
            axis_loc = view_location.copy()
            if pn:
                axis_loc[index] += offset
            else:
                axis_loc[index] -= offset

            axis_2d = location_3d_to_region_2d(area, region_3d, axis_loc)
            if axis_2d is None:
                continue
            axis_v = axis_2d - origin_2d
            if axis_v.length_squared < 1e-12:
                continue

            for screen_axis, screen_v in (
                ("x", origin_2d + Vector((9999, 0))),
                ("y", origin_2d + Vector((0, 9999))),
            ):
                angle = (180 * screen_v.angle(axis_v)) / math.pi
                distance = (screen_v - axis_v).length
                if data[screen_axis]["angle"] > angle and data[screen_axis]["distance"] > distance:
                    data[screen_axis]["distance"] = distance
                    data[screen_axis]["angle"] = angle
                    data[screen_axis]["axis"] = (axis, negative_axis) if pn else (negative_axis, axis)
    return data["x"]["axis"], data["y"]["axis"]


def _align_np_matrix_dot(np_co, matrix):
    import numpy as np
    np_co = np.insert(np_co, 3, 1, axis=1).T
    np_co[:] = np.dot(matrix, np_co)
    np_co /= np_co[3, :]
    np_co = np_co.T
    return np_co[:, :3]


def _align_vertices_co(obj, matrix=None):
    import numpy as np
    obj.update_from_editmode()
    mesh = obj.data
    vertices = mesh.vertices
    v_l = len(vertices)
    if v_l == 0:
        return np.array([b[:] for b in obj.bound_box], dtype=np.float32) if not matrix else _align_np_matrix_dot(np.array([b[:] for b in obj.bound_box], dtype=np.float32), matrix)
    np_co = np.zeros(v_l * 3, dtype=np.float32)
    vertices.foreach_get('co', np_co)
    np_co = np_co.reshape((v_l, 3))
    if matrix:
        np_co = _align_np_matrix_dot(np_co, matrix)
    return np_co


def _align_get_loc_matrix(location: Vector) -> Matrix:
    return Matrix.Translation(location)


def _align_get_rot_matrix(rotation: Euler) -> Matrix:
    return rotation.to_matrix().to_4x4()


def _align_get_sca_matrix(scale: Vector) -> Matrix:
    scale_mx = Matrix()
    for i in range(3):
        scale_mx[i][i] = scale[i]
    return scale_mx


def _align_get_matrix(ops, obj_matrix: Matrix, to: Matrix) -> Matrix:
    lo, ro, so = obj_matrix.decompose()
    lx, ly, lz = lo
    rx, ry, rz = ro.to_euler('XYZ')
    sx, sy, sz = so

    loc_t, rot_t, sc_t = to.decompose()
    tx, ty, tz = loc_t
    rot_x, rot_y, rot_z = rot_t.to_euler('XYZ')
    tsx, tsy, tsz = sc_t

    if ops.align_location:
        x = "X" in ops.align_location_axis
        y = "Y" in ops.align_location_axis
        z = "Z" in ops.align_location_axis
        loc = _align_get_loc_matrix(Vector((
            tx if x else lx,
            ty if y else ly,
            tz if z else lz,
        )))
    else:
        loc = _align_get_loc_matrix(lo)

    if ops.align_rotation:
        x = "X" in ops.align_rotation_axis
        y = "Y" in ops.align_rotation_axis
        z = "Z" in ops.align_rotation_axis
        rot = _align_get_rot_matrix(Euler((
            rot_x if x else rx,
            rot_y if y else ry,
            rot_z if z else rz,
        ), 'XYZ'))
    else:
        rot = _align_get_rot_matrix(ro.to_euler('XYZ'))

    if ops.align_scale:
        x = "X" in ops.align_scale_axis
        y = "Y" in ops.align_scale_axis
        z = "Z" in ops.align_scale_axis
        scale = _align_get_sca_matrix(Vector((
            tsx if x else sx,
            tsy if y else sy,
            tsz if z else sz,
        )))
    else:
        scale = _align_get_sca_matrix(so)
    return loc @ rot @ scale


def _align_from_vector_get_bound_box(cbb):
    xl = [c[0] for c in cbb]
    yl = [c[1] for c in cbb]
    zl = [c[2] for c in cbb]
    max_x, min_x = max(xl), min(xl)
    max_y, min_y = max(yl), min(yl)
    max_z, min_z = max(zl), min(zl)
    return [
        Vector((max_x, min_y, min_z)),
        Vector((max_x, min_y, max_z)),
        Vector((max_x, max_y, max_z)),
        Vector((max_x, max_y, min_z)),
        Vector((min_x, min_y, min_z)),
        Vector((min_x, min_y, max_z)),
        Vector((min_x, max_y, max_z)),
        Vector((min_x, max_y, min_z)),
    ]


def _align_get_count_bound_box(obj):
    import numpy as np
    mat = obj.matrix_world
    if obj.type in _ALIGN_VALID_OBJ_TYPE:
        if obj.type == "MESH":
            data = _align_vertices_co(obj, matrix=mat)
        else:
            data = np.array(tuple(mat @ Vector(i[:]) for i in obj.bound_box))
        min_c = np.min(data, axis=0)
        max_c = np.max(data, axis=0)
        return _align_from_vector_get_bound_box([Vector(min_c), Vector(max_c)])
    return [mat @ Vector(b) for b in obj.bound_box]


def _align_bound_box_center(bound_box):
    return (Vector(bound_box[0]) + Vector(bound_box[7])) / 2


class _AlignMeasure:
    def __init__(self, obj):
        self.__object__ = obj
        lm = _align_get_loc_matrix(obj.location)
        lm_inv = lm.inverted()
        self.__bound_box__ = [lm_inv @ Vector(v) for v in _align_get_count_bound_box(obj)]

    @property
    def name(self):
        return self.__object__.name

    @property
    def dimensions(self) -> Vector:
        return self.max_bound_box_point - self.min_bound_box_point

    @property
    def max_bound_box_point(self) -> Vector:
        import numpy as np
        return Vector(np.max(self.__bound_box__, axis=0))

    @property
    def min_bound_box_point(self) -> Vector:
        import numpy as np
        return Vector(np.min(self.__bound_box__, axis=0))

    @property
    def center(self) -> Vector:
        return self.__object__.location + (self.max_bound_box_point + self.min_bound_box_point) / 2

    @property
    def max(self) -> Vector:
        return self.__object__.location + self.max_bound_box_point

    @property
    def min(self) -> Vector:
        return self.__object__.location + self.min_bound_box_point


class _AlignMeasureObjects:
    def __init__(self, objects):
        self.__measures__ = [_AlignMeasure(obj) for obj in objects]
        self.__points__ = []
        for m in self.__measures__:
            self.__points__.extend([m.min, m.max])

    def __iter__(self):
        return iter(self.__measures__)

    @property
    def max(self) -> Vector:
        import numpy as np
        return Vector(np.max(self.__points__, axis=0))

    @property
    def min(self) -> Vector:
        import numpy as np
        return Vector(np.min(self.__points__, axis=0))

    @property
    def center(self) -> Vector:
        return (self.max + self.min) / 2

    @property
    def dimensions(self) -> Vector:
        return self.max - self.min

    @property
    def objs_sum_dimensions(self) -> Vector:
        v = Vector()
        for m in self.__measures__:
            v += m.dimensions
        return v

    @property
    def fixed_offset(self) -> Vector:
        return (self.dimensions - self.objs_sum_dimensions) / (len(self.__measures__) - 1)

    def sort_by_axis(self, axis: int):
        return sorted(self.__measures__, key=lambda k: k.center[axis])


def _align_prop_get(self, key, default):
    k = f"{self.align_mode}_{key}"
    return self[k] if k in self else default


def _align_prop_set(self, key, value):
    k = f"{self.align_mode}_{key}"
    self[k] = value


_ENUM_ALIGN_MODE = [
    ('ORIGINAL', '世界原点', '对齐到世界原点，和重置功能相同'),
    ('ACTIVE', '活动项', '对齐到活动物体（默认）'),
    ('CURSOR', '游标', '对齐到3D游标'),
    ('GROUND', '地面', '对齐到地面或射线投射坠落'),
    ('DISTRIBUTION', '分布', '分布对齐所选物体'),
    ('ALIGN', '常规对齐', '根据所选物体边界框对齐，可单独设置各轴（最小/中心/最大）'),
]

_ENUM_ALIGN_TARGET = [
    ('BOUNDS', '边界框', '按所选所有物体的整体边界框对齐'),
    ('ACTIVE', '目标物体 (活动项)', '默认按最后选中的活动物体边界框对齐'),
]

_ENUM_DISTRIBUTION_SORTED_AXIS = [
    ('0', 'X', '按X轴排序分布'),
    ('1', 'Y', '按Y轴排序分布'),
    ('2', 'Z', '按Z轴排序分布'),
]

_ENUM_DISTRIBUTION_MODE = [
    ('FIXED', '固定两端', '固定最远和最近的物体，按间距自动排列中间物体'),
    ('ADJUSTMENT', '固定间隔', '调整每个物体之间的距离（固定活动物体位置）'),
]

_ENUM_GROUND_DOWN_MODE = [
    ('ALL', '所有物体', '每个物体各自落地'),
    ('MINIMUM', '最低物体', '保持相对高度，以最低物体落地'),
]

_ENUM_GROUND_PLANE_MODE = [
    ('GROUND', '地面', '对齐到世界 Z=0 地面'),
    ('DESIGNATED_OBJECT', '到物体', '对齐到指定物体的最高Z面'),
    ('RAY_CASTING', '坠落', '向下投射射线，对齐到下方物体表面'),
]

_ENUM_AXIS = [
    ('X', 'X', '对齐X轴'),
    ('Y', 'Y', '对齐Y轴'),
    ('Z', 'Z', '对齐Z轴'),
]

_ALIGN_METHOD_ITEMS = [
    ('MIN', '最小点', '对齐到最小点'),
    ('CENTER', '中心', '中心对齐'),
    ('MAX', '最大点', '对齐到最大点'),
]


class OBJECT_OT_xelias_fast_align(bpy.types.Operator):
    """快速对齐物体（支持按目标物体/边界框/原点/活动项/游标/地面/分布）"""
    bl_idname = "object.xelias_fast_align"
    bl_label = "物体对齐"
    bl_options = {'REGISTER', 'UNDO'}

    align_mode: bpy.props.EnumProperty(
        name="对齐模式",
        items=_ENUM_ALIGN_MODE,
        default='ACTIVE',
    )
    align_target: bpy.props.EnumProperty(
        name="对齐基准",
        description="常规/视图对齐时的参考基准（默认按目标物体对齐）",
        items=_ENUM_ALIGN_TARGET,
        default='ACTIVE',
    )

    distribution_mode: bpy.props.EnumProperty(
        name="分布模式",
        items=_ENUM_DISTRIBUTION_MODE,
        default='FIXED',
    )
    distribution_adjustment_value: bpy.props.FloatProperty(
        name="分布间隔距离",
        default=1.0,
    )
    distribution_sorted_axis: bpy.props.EnumProperty(
        name="分布排序轴",
        items=_ENUM_DISTRIBUTION_SORTED_AXIS,
    )

    align_location: bpy.props.BoolProperty(
        name="位置",
        get=lambda self: _align_prop_get(self, "Location", default=True),
        set=lambda self, value: _align_prop_set(self, "Location", value),
    )
    align_rotation: bpy.props.BoolProperty(
        name="旋转",
        get=lambda self: _align_prop_get(self, "Rotate", default=False),
        set=lambda self, value: _align_prop_set(self, "Rotate", value),
    )
    align_scale: bpy.props.BoolProperty(
        name="缩放",
        get=lambda self: _align_prop_get(self, "Scale", default=False),
        set=lambda self, value: _align_prop_set(self, "Scale", value),
    )

    align_location_axis: bpy.props.EnumProperty(
        name="位置轴",
        items=_ENUM_AXIS,
        options={'ENUM_FLAG', 'SKIP_SAVE'},
    )
    align_rotation_axis: bpy.props.EnumProperty(
        name="旋转轴",
        get=lambda self: _align_prop_get(self, "rotation_euler_axis", default=7),
        set=lambda self, value: _align_prop_set(self, "rotation_euler_axis", value),
        items=_ENUM_AXIS,
        options={'ENUM_FLAG', 'SKIP_SAVE'},
    )
    align_scale_axis: bpy.props.EnumProperty(
        name="缩放轴",
        get=lambda self: _align_prop_get(self, "scale_axis", default=7),
        set=lambda self, value: _align_prop_set(self, "scale_axis", value),
        items=_ENUM_AXIS,
        options={'ENUM_FLAG', 'SKIP_SAVE'},
    )

    ground_down_mode: bpy.props.EnumProperty(
        name="下降模式",
        items=_ENUM_GROUND_DOWN_MODE,
    )
    ground_plane_mode: bpy.props.EnumProperty(
        name="地面平面模式",
        items=_ENUM_GROUND_PLANE_MODE,
    )
    ground_object_name: bpy.props.StringProperty(
        name="到物体",
        description="对齐到地面物体",
    )
    ground_ray_casting_rotation: bpy.props.BoolProperty(
        name="光线投射旋转",
        default=True,
    )

    align_x_method: bpy.props.EnumProperty(name="X", items=_ALIGN_METHOD_ITEMS, default='CENTER')
    align_y_method: bpy.props.EnumProperty(name="Y", items=_ALIGN_METHOD_ITEMS, default='CENTER')
    align_z_method: bpy.props.EnumProperty(name="Z", items=_ALIGN_METHOD_ITEMS, default='CENTER')

    @classmethod
    def description(cls, context, properties):
        mode = properties.align_mode
        tips = "\nCtrl: 仅旋转  Shift: 仅缩放  Alt: 仅位置"
        if mode == 'ORIGINAL':
            return "对齐到世界原点（位置/旋转/缩放）" + tips
        if mode == 'ACTIVE':
            return "对齐到活动物体（最后选中的目标物体）" + tips
        if mode == 'CURSOR':
            return "对齐到3D游标" + tips
        if mode == 'GROUND':
            if properties.ground_plane_mode == 'RAY_CASTING':
                return "向下投射射线，将物体坠落到下方物体表面"
            return "将物体对齐到地面 (Z=0)"
        if mode == 'DISTRIBUTION':
            return "按指定轴等距分布所选物体"
        if mode == 'ALIGN':
            return "按边界框或目标物体进行各轴对齐"
        return "对齐物体"

    @classmethod
    def poll(cls, context):
        return bool(context.selected_objects)

    def _draw_original_like(self, layout):
        row = layout.row()
        row.prop(self, 'align_rotation')
        sub = row.row()
        sub.active = self.align_rotation
        sub.prop(self, 'align_rotation_axis')

        row = layout.row()
        row.prop(self, 'align_scale')
        sub = row.row()
        sub.active = self.align_scale
        sub.prop(self, 'align_scale_axis')

        row = layout.row()
        row.prop(self, 'align_location')
        sub = row.row()
        sub.active = self.align_location
        sub.prop(self, 'align_location_axis')

    def draw(self, context):
        layout = self.layout
        col = layout.column()
        mode = self.align_mode
        if mode in ('ORIGINAL', 'ACTIVE', 'CURSOR'):
            self._draw_original_like(col)
        elif mode == 'DISTRIBUTION':
            c = col.column(align=True)
            row = c.row()
            row.label(text="排序轴")
            row.prop(self, 'distribution_sorted_axis', expand=True)
            col.separator()
            row = c.row()
            row.label(text="位置轴")
            row.prop(self, 'align_location_axis')
            if self.distribution_mode == 'ADJUSTMENT':
                col.prop(self, 'distribution_adjustment_value')
            col.row().prop(self, 'distribution_mode', expand=True)
        elif mode == 'GROUND':
            c = col.column(align=True)
            if self.ground_plane_mode != 'RAY_CASTING':
                c.label(text="下降模式")
                c.row().prop(self, 'ground_down_mode', expand=True)
            else:
                c.prop(self, 'ground_ray_casting_rotation')
            c.separator()
            if self.ground_plane_mode == 'DESIGNATED_OBJECT':
                c.prop_search(self, 'ground_object_name', context.scene, 'objects')
            c.label(text="地面模式")
            c.prop(self, 'ground_plane_mode', expand=True)
            c.separator()
        elif mode == 'ALIGN':
            col.row().prop(self, 'align_target', expand=True)
            col.separator()
            for ax, prop_name in (('X', 'align_x_method'), ('Y', 'align_y_method'), ('Z', 'align_z_method')):
                row = col.row()
                row.label(text=ax)
                row.active = (ax in self.align_location_axis)
                row.prop(self, prop_name, expand=True)
            col.separator()
            col.row().prop(self, 'align_location_axis')

        col.separator()
        col.column().prop(self, 'align_mode', expand=True)

    def invoke(self, context, event):
        if event.ctrl or event.shift or event.alt:
            self.align_rotation = event.ctrl
            self.align_scale = event.shift
            self.align_location = event.alt
            self.align_location_axis = self.align_rotation_axis = self.align_scale_axis = {'X', 'Y', 'Z'}
        return self.execute(context)

    def execute(self, context):
        context.view_layer.update()
        mode = self.align_mode
        if mode == 'ORIGINAL':
            for obj in context.selected_objects:
                obj.matrix_world = _align_get_matrix(self, obj.matrix_world, Matrix())
                context.view_layer.update()
        elif mode == 'ACTIVE':
            target = context.active_object or context.selected_objects[0]
            target_mat = target.matrix_world.copy()
            for obj in context.selected_objects:
                if obj == target:
                    continue
                obj.matrix_world = _align_get_matrix(self, obj.matrix_world, target_mat)
                context.view_layer.update()
        elif mode == 'CURSOR':
            cursor_mat = context.scene.cursor.matrix.copy()
            for obj in context.selected_objects:
                obj.matrix_world = _align_get_matrix(self, obj.matrix_world, cursor_mat)
                context.view_layer.update()
        elif mode == 'ALIGN':
            self._exec_align(context)
        elif mode == 'GROUND':
            self._exec_ground(context)
        elif mode == 'DISTRIBUTION':
            self._exec_distribution(context)
        context.view_layer.update()
        return {'FINISHED'}

    def _mix_loc(self, matrix_items):
        items = ["MIN", "CENTER", "MAX"]
        x = items.index(self.align_x_method)
        y = items.index(self.align_y_method)
        z = items.index(self.align_z_method)
        return Vector((matrix_items[x].x, matrix_items[y].y, matrix_items[z].z))

    def _mix_two_loc(self, a, b):
        return Vector((
            a.x if "X" in self.align_location_axis else b.x,
            a.y if "Y" in self.align_location_axis else b.y,
            a.z if "Z" in self.align_location_axis else b.z,
        ))

    def _exec_align(self, context):
        dep = context.evaluated_depsgraph_get()
        dep_objs = [obj.evaluated_get(dep) for obj in context.selected_objects]
        if not dep_objs:
            return
        measures = _AlignMeasureObjects(dep_objs)
        active = context.active_object
        if (
            self.align_target == 'ACTIVE'
            and active is not None
            and active in context.selected_objects
        ):
            active_measure = next((m for m in measures if m.name == active.name), None)
            if active_measure is not None:
                to_loc = self._mix_loc([active_measure.min, active_measure.center, active_measure.max])
            else:
                to_loc = self._mix_loc([measures.min, measures.center, measures.max])
        else:
            to_loc = self._mix_loc([measures.min, measures.center, measures.max])

        for m in measures:
            if (
                self.align_target == 'ACTIVE'
                and active is not None
                and active in context.selected_objects
                and m.name == active.name
            ):
                continue
            obj = m.__object__
            rot = _align_get_rot_matrix(obj.rotation_euler)
            sca = _align_get_sca_matrix(obj.scale)
            bp = m.min_bound_box_point
            to = to_loc - self._mix_loc([bp, Vector(), bp * -1])
            loc = _align_get_loc_matrix(self._mix_two_loc(to, obj.location))
            context.view_layer.update()
            context.scene.objects[m.name].matrix_world = loc @ rot @ sca
            context.view_layer.update()

    def _exec_distribution(self, context):
        dep = context.evaluated_depsgraph_get()
        dep_objs = [obj.evaluated_get(dep) for obj in context.selected_objects]
        if len(dep_objs) < 2:
            return
        measures = _AlignMeasureObjects(dep_objs)
        items = measures.sort_by_axis(int(self.distribution_sorted_axis))

        if self.distribution_mode == "FIXED":
            offset = measures.min.copy()
            for item in items:
                obj = item.__object__
                rot = _align_get_rot_matrix(obj.rotation_euler)
                sca = _align_get_sca_matrix(obj.scale)
                loc = _align_get_loc_matrix(self._mix_two_loc(offset - item.min_bound_box_point, obj.location))
                context.view_layer.update()
                context.scene.objects[item.name].matrix_world = loc @ rot @ sca
                context.view_layer.update()
                offset += measures.fixed_offset + item.dimensions
        elif self.distribution_mode == "ADJUSTMENT":
            dav = self.distribution_adjustment_value
            dv = Vector((dav, dav, dav))
            names = [i.name for i in items]
            if context.active_object and context.active_object.name in names:
                active_index = names.index(context.active_object.name)
            else:
                active_index = 0
            active = items[active_index]
            for orientation, offset, sub_items in (
                ("positive", active.max.copy(), items[active_index + 1:]),
                ("negative", active.min.copy(), list(reversed(items[:active_index]))),
            ):
                is_negative = (orientation == "negative")
                for item in sub_items:
                    obj = item.__object__
                    rot = _align_get_rot_matrix(obj.rotation_euler)
                    sca = _align_get_sca_matrix(obj.scale)
                    if is_negative:
                        loc_a = offset - dv - item.max_bound_box_point
                        offset = loc_a + item.min_bound_box_point
                    else:
                        loc_a = offset + dv - item.min_bound_box_point
                        offset = loc_a + item.max_bound_box_point
                    loc = _align_get_loc_matrix(self._mix_two_loc(loc_a, obj.location))
                    context.view_layer.update()
                    context.scene.objects[item.name].matrix_world = loc @ rot @ sca
                    context.view_layer.update()

    def _exec_ground(self, context):
        dep = context.evaluated_depsgraph_get()
        if self.ground_plane_mode == "RAY_CASTING":
            self._exec_ground_ray_casting(context, dep)
            return
        to_z = 0.0
        if self.ground_plane_mode == "DESIGNATED_OBJECT":
            if not self.ground_object_name or self.ground_object_name not in context.scene.objects:
                return
            ground_obj = context.scene.objects[self.ground_object_name]
            to_z = max(c.z for c in _align_get_count_bound_box(ground_obj))

        min_z = None
        for obj in context.selected_objects:
            bound_box = _align_get_count_bound_box(obj)
            z = min(c.z for c in bound_box)
            if self.ground_down_mode == "ALL":
                context.view_layer.update()
                l = _align_get_loc_matrix(Vector((0, 0, to_z - z))) @ _align_get_loc_matrix(obj.location)
                r = _align_get_rot_matrix(obj.rotation_euler)
                s = _align_get_sca_matrix(obj.scale)
                obj.matrix_world = l @ r @ s
                context.view_layer.update()
            elif self.ground_down_mode == "MINIMUM":
                if min_z is None or z < min_z:
                    min_z = z
        if self.ground_down_mode == "MINIMUM" and min_z is not None:
            for obj in context.selected_objects:
                context.view_layer.update()
                l = _align_get_loc_matrix(Vector((0, 0, to_z - min_z))) @ _align_get_loc_matrix(obj.location)
                r = _align_get_rot_matrix(obj.rotation_euler)
                s = _align_get_sca_matrix(obj.scale)
                obj.matrix_world = l @ r @ s
                context.view_layer.update()

    def _exec_ground_ray_casting(self, context, dep):
        for obj in context.selected_objects:
            context.view_layer.update()
            if self.ground_ray_casting_rotation:
                center_point = _align_bound_box_center(_align_get_count_bound_box(obj))
                result, location, normal, index, o, matrix = context.scene.ray_cast(
                    dep,
                    center_point + Vector((0, 0, -0.5)),
                    Vector((0, 0, -1)),
                )
                if result:
                    rot = _align_get_rot_matrix(Euler(normal, 'XYZ'))
                    loc = _align_get_loc_matrix(obj.location)
                    sca = _align_get_sca_matrix(obj.scale)
                    obj.matrix_world = loc @ rot @ sca

                    rot = _align_get_rot_matrix(obj.rotation_euler)
                    ot = _align_get_loc_matrix(obj.matrix_world.translation)
                    center_point = _align_bound_box_center(_align_get_count_bound_box(obj))
                    loc = _align_get_loc_matrix(location - Vector((0, 0, (ot.inverted() @ center_point).z)))
                    sca = _align_get_sca_matrix(obj.scale)
                    obj.matrix_world = loc @ rot @ sca
            else:
                point = _align_bound_box_center(_align_get_count_bound_box(obj))
                result, location, normal, index, o, matrix = context.scene.ray_cast(
                    dep,
                    point + Vector((0, 0, -0.5)),
                    Vector((0, 0, -1)),
                )
                if result:
                    ot = _align_get_loc_matrix(obj.matrix_world.translation)
                    diff = location - Vector((0, 0, (ot.inverted() @ point).z))
                    loc = _align_get_loc_matrix(diff)
                    rot = _align_get_rot_matrix(obj.rotation_euler)
                    sca = _align_get_sca_matrix(obj.scale)
                    obj.matrix_world = loc @ rot @ sca
            context.view_layer.update()


class OBJECT_OT_xelias_align_by_view(bpy.types.Operator):
    """按当前观察视角对齐所选物体（默认按目标物体对齐）"""
    bl_idname = "object.xelias_align_by_view"
    bl_label = "按视角对齐物体"
    bl_options = {'REGISTER', 'UNDO'}

    align_mode: bpy.props.EnumProperty(
        name="对齐方向",
        items=[
            ("Align_Left_Up", "左上", "向视图左上对齐"),
            ("Align_Up", "上", "向视图上方对齐"),
            ("Align_Right_Up", "右上", "向视图右上对齐"),
            ("Align_Left", "左", "向视图左侧对齐"),
            ("Align_Center", "中心", "向视图中心对齐"),
            ("Align_Right", "右", "向视图右侧对齐"),
            ("Align_Left_Down", "左下", "向视图左下对齐"),
            ("Align_Down", "下", "向视图下方对齐"),
            ("Align_Right_Down", "右下", "向视图右下对齐"),
        ],
    )
    align_target: bpy.props.EnumProperty(
        name="对齐基准",
        items=_ENUM_ALIGN_TARGET,
        default='ACTIVE',
    )

    @classmethod
    def poll(cls, context):
        return bool(context.selected_objects)

    def draw(self, context):
        self.layout.row().prop(self, 'align_target', expand=True)
        self.draw_nine_square_box(self.layout, show_text=True, ops=self)

    @staticmethod
    def draw_nine_square_box(layout, show_text=False, ops=None, align_target='ACTIVE'):
        col = layout.column(align=True)
        args = dict(show_text=show_text, ops=ops, align_target=align_target)
        for row_items in (
            ('Align_Left_Up', 'Align_Up', 'Align_Right_Up'),
            ('Align_Left', 'Align_Center', 'Align_Right'),
            ('Align_Left_Down', 'Align_Down', 'Align_Right_Down'),
        ):
            row = col.row(align=True)
            for ident in row_items:
                OBJECT_OT_xelias_align_by_view._item_(row, ident, **args)

    @staticmethod
    def _item_(layout, identifier, show_text=False, ops=None, align_target='ACTIVE'):
        zh_names = {
            'Align_Left_Up': '左上',
            'Align_Up': '上',
            'Align_Right_Up': '右上',
            'Align_Left': '左',
            'Align_Center': '中心',
            'Align_Right': '右',
            'Align_Left_Down': '左下',
            'Align_Down': '下',
            'Align_Right_Down': '右下',
        }
        text = zh_names.get(identifier, '') if show_text else ''
        icon_id = _get_align_icon(identifier)
        if ops is not None:
            layout.context_pointer_set('ops', ops)
            o = layout.operator('wm.context_set_enum', icon_value=icon_id, text=text)
            o.data_path = 'ops.align_mode'
            o.value = identifier
        else:
            op = layout.operator(OBJECT_OT_xelias_align_by_view.bl_idname, icon_value=icon_id, text=text)
            op.align_mode = identifier
            op.align_target = align_target

    def execute(self, context):
        context.view_layer.update()
        (x, x_), (y, y_) = _align_screen_relevant_direction_3d_axis(context)
        axis_items = {
            'Align_Left_Up': {x_, y},
            'Align_Up': {y},
            'Align_Right_Up': {x, y},
            'Align_Left': {x_},
            'Align_Right': {x},
            'Align_Left_Down': {x_, y_},
            'Align_Down': {y_},
            'Align_Right_Down': {x, y_},
            'Align_Center': {'X', 'Y', 'Z'},
        }
        axis = axis_items[self.align_mode]
        args = dict(align_mode='ALIGN', align_target=self.align_target)
        for i in axis:
            value = 'MIN' if len(i) >= 2 else 'MAX'
            if self.align_mode == 'Align_Center':
                value = 'CENTER'
            args[f'align_{i[-1].lower()}_method'] = value
        args['align_location_axis'] = {i[-1] for i in axis}
        args['align_location'] = True

        context.view_layer.update()
        bpy.ops.object.xelias_fast_align(**args)
        context.view_layer.update()
        return {'FINISHED'}


def _draw_align_distribution_x(layout, x, show_text=True):
    op = layout.operator(
        OBJECT_OT_xelias_fast_align.bl_idname,
        text="水平分布" if show_text else "",
        icon_value=_get_align_icon('Align_Distribution_X'),
    )
    op.align_mode = 'DISTRIBUTION'
    op.distribution_sorted_axis = str(_ALIGN_AXIS.index(x[-1]))
    op.align_location_axis = {x[-1]}
    op.align_location = True


def _draw_align_distribution_y(layout, y, show_text=True):
    op = layout.operator(
        OBJECT_OT_xelias_fast_align.bl_idname,
        text="垂直分布" if show_text else "",
        icon_value=_get_align_icon('Align_Distribution_Y'),
    )
    op.align_mode = 'DISTRIBUTION'
    op.distribution_sorted_axis = str(_ALIGN_AXIS.index(y[-1]))
    op.align_location_axis = {y[-1]}
    op.align_location = True


def _draw_align_center(layout, direction, align_target='ACTIVE'):
    (x, _), (y, _) = direction
    for icon_name, loc_axis in (('Align_Center_X', {y[-1]}), ('Align_Center_Y', {x[-1]})):
        op = layout.operator(
            OBJECT_OT_xelias_fast_align.bl_idname,
            icon_value=_get_align_icon(icon_name),
            text="",
        )
        op.align_mode = 'ALIGN'
        op.align_target = align_target
        op.align_location = True
        op.align_location_axis = loc_axis
        for ax in _ALIGN_AXIS:
            setattr(op, f'align_{ax.lower()}_method', 'CENTER')


def _draw_align_ground(layout, show_text=True):
    op = layout.operator(
        OBJECT_OT_xelias_fast_align.bl_idname,
        text="落地" if show_text else "",
        icon='IMPORT',
    )
    op.align_mode = 'GROUND'
    op.ground_down_mode = 'ALL'
    op.ground_plane_mode = 'GROUND'
    op.align_location_axis = {'Z'}
    op.align_location = True


def _draw_align_fall(layout, show_text=True):
    op = layout.operator(
        OBJECT_OT_xelias_fast_align.bl_idname,
        text="坠落" if show_text else "",
        icon='AXIS_TOP',
    )
    op.align_mode = 'GROUND'
    op.ground_down_mode = 'ALL'
    op.ground_plane_mode = 'RAY_CASTING'
    op.align_location_axis = {'Z'}
    op.align_location = True


class VIEW3D_MT_xelias_align_pie(bpy.types.Menu):
    bl_label = "Xelias 对齐菜单 (Alt+D)"
    bl_idname = "VIEW3D_MT_PIE_XELIAS_ALIGN"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        align_target = getattr(scene, "xelias_align_target", 'ACTIVE')
        item = OBJECT_OT_xelias_align_by_view._item_
        pie = layout.menu_pie()

        # 左、右、下、上
        item(pie, 'Align_Left', False, align_target=align_target)
        item(pie, 'Align_Right', False, align_target=align_target)
        item(pie, 'Align_Down', False, align_target=align_target)
        item(pie, 'Align_Up', False, align_target=align_target)

        direction = _align_screen_relevant_direction_3d_axis(context)
        (x, _), (y, _) = direction

        # 左上：垂直分布
        _draw_align_distribution_y(pie, y, show_text=True)

        # 右上：中心对齐 (水平中心 / 垂直中心)
        col = pie.column(align=True)
        col.scale_y = 1.3
        _draw_align_center(col, direction, align_target=align_target)

        # 左下：水平分布
        _draw_align_distribution_x(pie, x, show_text=True)

        # 右下：坠落 + 落地 + 目标切换
        col = pie.column(align=True)
        col.scale_y = 1.4
        _draw_align_fall(col, show_text=True)
        _draw_align_ground(col, show_text=True)
        col.prop(scene, "xelias_align_target", text="")


def _register_align_keymaps():
    _unregister_align_keymaps()
    wm = bpy.context.window_manager
    kc = wm.keyconfigs.addon
    if kc is None:
        return
    km = kc.keymaps.new(name='Object Mode', space_type='EMPTY', region_type='WINDOW')
    kmi = km.keymap_items.new(
        idname='wm.call_menu_pie',
        type='D',
        value='PRESS',
        alt=True,
    )
    kmi.properties.name = VIEW3D_MT_xelias_align_pie.bl_idname
    _align_keymaps.append((km, kmi))


def _unregister_align_keymaps():
    for km, kmi in _align_keymaps:
        try:
            km.keymap_items.remove(kmi)
        except Exception:
            pass
    _align_keymaps.clear()


_PRINT_PRESETS_MM = {
    'A3': (297.0, 420.0),
    'A4': (210.0, 297.0),
    'A5': (148.0, 210.0),
    'B4': (250.0, 353.0),
    'B5': (176.0, 250.0),
    'LETTER': (215.9, 279.4),
}
_PRINT_MM_PER_UNIT = {
    'MM': 1.0,
    'CM': 10.0,
    'INCH': 25.4,
}
_print_updating = False


def _calc_print_pixels(scene):
    unit = getattr(scene, "xelias_print_unit", 'MM')
    factor = _PRINT_MM_PER_UNIT.get(unit, 1.0)
    dpi = max(1, int(getattr(scene, "xelias_print_dpi", 300)))
    w_in = max(0.001, float(getattr(scene, "xelias_print_width", 210.0))) * factor / 25.4
    h_in = max(0.001, float(getattr(scene, "xelias_print_height", 297.0))) * factor / 25.4
    return max(1, round(w_in * dpi)), max(1, round(h_in * dpi))


def _update_print_from_preset(self, context):
    global _print_updating
    if _print_updating:
        return
    preset = getattr(self, "xelias_print_preset", 'A4')
    if preset not in _PRINT_PRESETS_MM:
        return
    w_mm, h_mm = _PRINT_PRESETS_MM[preset]
    if getattr(self, "xelias_print_orientation", 'PORTRAIT') == 'LANDSCAPE':
        w_mm, h_mm = h_mm, w_mm
    factor = _PRINT_MM_PER_UNIT.get(getattr(self, "xelias_print_unit", 'MM'), 1.0)
    _print_updating = True
    try:
        self.xelias_print_width = round(w_mm / factor, 4)
        self.xelias_print_height = round(h_mm / factor, 4)
    finally:
        _print_updating = False


def _update_print_custom_check(self, context):
    global _print_updating
    if _print_updating:
        return
    preset = getattr(self, "xelias_print_preset", 'A4')
    if preset not in _PRINT_PRESETS_MM:
        return
    w_mm, h_mm = _PRINT_PRESETS_MM[preset]
    if getattr(self, "xelias_print_orientation", 'PORTRAIT') == 'LANDSCAPE':
        w_mm, h_mm = h_mm, w_mm
    factor = _PRINT_MM_PER_UNIT.get(getattr(self, "xelias_print_unit", 'MM'), 1.0)
    expected_w = round(w_mm / factor, 4)
    expected_h = round(h_mm / factor, 4)
    if abs(self.xelias_print_width - expected_w) > 1e-3 or abs(self.xelias_print_height - expected_h) > 1e-3:
        _print_updating = True
        try:
            self.xelias_print_preset = 'CUSTOM'
        finally:
            _print_updating = False


class SCENE_OT_xelias_apply_print_resolution(bpy.types.Operator):
    """按打印物理尺寸和 DPI 自动计算像素并应用到渲染输出分辨率"""
    bl_idname = "scene.xelias_apply_print_resolution"
    bl_label = "应用到渲染分辨率"
    bl_description = "按打印尺寸和 DPI 计算像素，并设置渲染分辨率（同时将分辨率百分比设为 100%）"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        scene = context.scene
        px_w, px_h = _calc_print_pixels(scene)
        scene.render.resolution_x = px_w
        scene.render.resolution_y = px_h
        scene.render.resolution_percentage = 100
        scene.render.pixel_aspect_x = 1.0
        scene.render.pixel_aspect_y = 1.0
        self.report(
            {'INFO'},
            f"已设置渲染分辨率: {px_w} × {px_h} px (100%, {scene.xelias_print_dpi} DPI)",
        )
        return {'FINISHED'}


class VIEW3D_PT_select_by_normal_panel(bpy.types.Panel):
    """创建一个面板放置按钮"""
    bl_label = "Xelias"
    bl_idname = "VIEW3D_PT_select_by_normal_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "工具"

    def draw(self, context):
        layout = self.layout

        col = layout.column(align=True)
        col.label(text="选择并标记:")

        # 创建操作符并直接传递属性
        props = col.operator("mesh.select_by_normal_and_mark_seam")
        props.angle_threshold = context.scene.normal_angle_threshold

        # 显示可调整的阈值
        col.prop(context.scene, "normal_angle_threshold")

        layout.separator()

        col = layout.column(align=True)
        col.label(text="网格数据:")
        col.operator(
            "object.make_selected_meshes_single_user",
            icon='MESH_DATA'
        )

        layout.separator()

        col = layout.column(align=True)
        col.label(text="按面调平 (先编辑模式选面，退出后点击):")
        row = col.row(align=True)
        props = row.operator(
            "object.xelias_flatten_by_selected_face",
            text="按面水平 (+Z)",
            icon='MOD_MESHDEFORM'
        )
        props.direction = 'UP'
        props_down = row.operator(
            "object.xelias_flatten_by_selected_face",
            text="贴地 (-Z)",
        )
        props_down.direction = 'DOWN'
        props_near = col.operator(
            "object.xelias_flatten_by_selected_face",
            text="按面对齐最近轴 (调平)",
            icon='ORIENTATION_LOCAL'
        )
        props_near.direction = 'NEAREST'

        layout.separator()

        box = layout.box()
        box.label(text="物体对齐 (Alt+D 饼菜单)", icon='ALIGN_CENTER')
        box.row().prop(context.scene, "xelias_align_target", expand=True)
        if getattr(context.space_data, 'region_3d', None):
            align_target = context.scene.xelias_align_target
            direction = _align_screen_relevant_direction_3d_axis(context)
            (ax_x, _), (ax_y, _) = direction
            row = box.row(align=True)
            OBJECT_OT_xelias_align_by_view.draw_nine_square_box(
                row, show_text=False, align_target=align_target
            )
            col_center = row.column(align=True)
            col_center.scale_y = 1.5
            col_center.scale_x = 1.3
            _draw_align_center(col_center, direction, align_target=align_target)

            col_dist = row.column(align=True)
            _draw_align_distribution_x(col_dist, ax_x, show_text=True)
            _draw_align_distribution_y(col_dist, ax_y, show_text=True)
            _draw_align_ground(col_dist, show_text=True)

            col_ref = box.row(align=True)
            op_orig = col_ref.operator(OBJECT_OT_xelias_fast_align.bl_idname, text="原点", icon='OBJECT_ORIGIN')
            op_orig.align_mode = 'ORIGINAL'
            op_orig.align_location = True
            op_act = col_ref.operator(OBJECT_OT_xelias_fast_align.bl_idname, text="活动项", icon='RESTRICT_SELECT_OFF')
            op_act.align_mode = 'ACTIVE'
            op_act.align_location = True
            op_cur = col_ref.operator(OBJECT_OT_xelias_fast_align.bl_idname, text="游标", icon='PIVOT_CURSOR')
            op_cur.align_mode = 'CURSOR'
            op_cur.align_location = True
            _draw_align_fall(box, show_text=True)
            if not context.selected_objects:
                box.label(text="请先选中至少一个物体", icon='INFO')

        layout.separator()

        col = layout.column(align=True)
        col.label(text="自定义属性:")
        col.operator("object.add_linear_color_custom_property", icon='COLOR')

        layout.separator()

        col = layout.column(align=True)
        col.label(text="顶点组:")
        col.operator("object.clear_selected_vertex_groups", icon='GROUP_VERTEX')

        layout.separator()

        col = layout.column(align=True)
        col.label(text="文件:")
        col.operator("file.clean_missing_resources", icon='TRASH')

        layout.separator()
        box = layout.box()
        box.label(text="产品 360° 展示", icon='DRIVER_ROTATIONAL_DIFFERENCE')
        target = _active_target(context)
        if target:
            box.label(text=f"产品中心: {target.name}", icon='EMPTY_AXIS')
            row = box.row()
            row.operator_context = 'INVOKE_DEFAULT'
            row.scale_y = 1.6
            row.operator("scene.xelias_create_orbit_camera", text="新建 360° 相机", icon='OUTLINER_OB_CAMERA')
            cameras = [cam for cam in context.view_layer.objects if _orbit_has_rig(cam, target)]
            for camera in sorted(cameras, key=lambda cam: cam.get('orbit_start', 1)):
                row = box.row(align=True)
                row.operator("scene.xelias_use_orbit_camera", text=camera.name, icon='OUTLINER_OB_CAMERA',
                             depress=context.scene.camera == camera).camera_name = camera.name
                row.operator_context = 'INVOKE_DEFAULT'
                row.operator("scene.xelias_create_orbit_camera", text="", icon='PREFERENCES').camera_name = camera.name
        else:
            box.label(text="先选中一个 Empty 作为产品旋转中心", icon='INFO')
            box.label(text="只填写俯视角度和每张转角", icon='FILE_IMAGE')
            row = box.row()
            row.scale_y = 1.6
            row.operator_context = 'INVOKE_DEFAULT'
            row.enabled = any(_orbit_target(obj) for obj in context.view_layer.objects)
            row.operator("scene.xelias_create_orbit_camera", text="选 Empty 并创建 360° 相机", icon='OUTLINER_OB_CAMERA')

        layout.separator()
        col = layout.column(align=True)
        col.label(text="相机标记:")
        col.operator("scene.create_camera_timeline_markers", icon='MARKER')

        if HAS_LIGHT_LINKING:
            layout.separator()
            col = layout.column(align=True)
            col.label(text="灯光链接")
            row = col.row(align=True)
            row.operator("object.xelias_edit_light_linking", text="添加", icon='ADD').action = 'ADD'
            row.operator("object.xelias_edit_light_linking", text="移除", icon='REMOVE').action = 'REMOVE'

        layout.separator()
        box = layout.box()
        box.label(text="打印尺寸 / DPI 计算", icon='OUTPUT')
        row = box.row(align=True)
        row.prop(context.scene, "xelias_print_preset", text="")
        row.prop(context.scene, "xelias_print_orientation", expand=True)
        row = box.row(align=True)
        row.prop(context.scene, "xelias_print_width", text="宽")
        row.prop(context.scene, "xelias_print_height", text="高")
        row.prop(context.scene, "xelias_print_unit", text="")
        box.prop(context.scene, "xelias_print_dpi", text="DPI")
        px_w, px_h = _calc_print_pixels(context.scene)
        box.label(text=f"目标像素: {px_w} × {px_h} px", icon='IMAGE_DATA')
        box.operator("scene.xelias_apply_print_resolution", icon='CHECKMARK')

# 存储属性
def register_properties():
    bpy.types.Scene.normal_angle_threshold = bpy.props.FloatProperty(
        name="法线角度阈值",
        description="判断法线相似的角度阈值（度）",
        default=5.0,
        min=0.0,
        max=180.0
    )
    bpy.types.Scene.xelias_align_target = bpy.props.EnumProperty(
        name="对齐基准",
        description="对齐参考基准（默认按目标物体对齐）",
        items=_ENUM_ALIGN_TARGET,
        default='ACTIVE',
    )
    bpy.types.Scene.xelias_print_preset = bpy.props.EnumProperty(
        name="纸张预设",
        description="选择常用打印尺寸预设或自定义尺寸",
        items=(
            ('A4', "A4 (210×297mm)", "A4 标准尺寸"),
            ('A3', "A3 (297×420mm)", "A3 标准尺寸"),
            ('A5', "A5 (148×210mm)", "A5 标准尺寸"),
            ('B4', "B4 (250×353mm)", "B4 标准尺寸"),
            ('B5', "B5 (176×250mm)", "B5 标准尺寸"),
            ('LETTER', "Letter (8.5×11in)", "美标 Letter 尺寸"),
            ('CUSTOM', "自定义", "自定义打印宽高"),
        ),
        default='A4',
        update=_update_print_from_preset,
    )
    bpy.types.Scene.xelias_print_orientation = bpy.props.EnumProperty(
        name="方向",
        description="打印纸张方向",
        items=(
            ('PORTRAIT', "竖向", "竖向排版"),
            ('LANDSCAPE', "横向", "横向排版"),
        ),
        default='PORTRAIT',
        update=_update_print_from_preset,
    )
    bpy.types.Scene.xelias_print_unit = bpy.props.EnumProperty(
        name="单位",
        description="打印尺寸单位",
        items=(
            ('MM', "mm", "毫米"),
            ('CM', "cm", "厘米"),
            ('INCH', "in", "英寸"),
        ),
        default='MM',
        update=_update_print_from_preset,
    )
    bpy.types.Scene.xelias_print_width = bpy.props.FloatProperty(
        name="打印宽度",
        description="打印物理宽度",
        default=210.0,
        min=0.01,
        max=100000.0,
        precision=2,
        update=_update_print_custom_check,
    )
    bpy.types.Scene.xelias_print_height = bpy.props.FloatProperty(
        name="打印高度",
        description="打印物理高度",
        default=297.0,
        min=0.01,
        max=100000.0,
        precision=2,
        update=_update_print_custom_check,
    )
    bpy.types.Scene.xelias_print_dpi = bpy.props.IntProperty(
        name="DPI",
        description="打印分辨率（每英寸像素数）",
        default=300,
        min=1,
        max=2400,
    )

def unregister_properties():
    for prop in (
        "xelias_print_dpi",
        "xelias_print_height",
        "xelias_print_width",
        "xelias_print_unit",
        "xelias_print_orientation",
        "xelias_print_preset",
        "xelias_align_target",
        "normal_angle_threshold",
    ):
        if hasattr(bpy.types.Scene, prop):
            delattr(bpy.types.Scene, prop)

# 注册和注销
classes = (
    OBJECT_OT_add_linear_color_custom_property,
    OBJECT_OT_clear_selected_vertex_groups,
    OBJECT_OT_make_selected_meshes_single_user,
    OBJECT_OT_xelias_flatten_by_selected_face,
    FILE_OT_clean_missing_resources,
    SCENE_OT_create_camera_timeline_markers,
    SCENE_OT_xelias_create_orbit_camera,
    SCENE_OT_xelias_use_orbit_camera,
    SCENE_OT_xelias_apply_print_resolution,
    MESH_OT_select_by_normal_and_mark_seam,
    OBJECT_OT_edit_light_linking,
    OBJECT_OT_xelias_fast_align,
    OBJECT_OT_xelias_align_by_view,
    VIEW3D_MT_xelias_align_pie,
    VIEW3D_PT_select_by_normal_panel,
)

def register():
    _load_align_icons()
    register_properties()
    for cls in classes:
        bpy.utils.register_class(cls)
    _register_align_keymaps()

def unregister():
    _unregister_align_keymaps()
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    unregister_properties()
    _unload_align_icons()

if __name__ == "__main__":
    register()
