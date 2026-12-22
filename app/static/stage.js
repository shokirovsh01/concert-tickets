// Concert scenery and instruments adapted from the team's Ticketon stage.
// World units are metres. The first row faces the screen in the -Z direction.
import * as T from './three.min.js';

export function createStage(canvas, choose, onHover, onFailure) {
  const renderer = new T.WebGLRenderer({ canvas, antialias: true, alpha: false });
  const scene = new T.Scene(),
    camera = new T.PerspectiveCamera(48, 1, 0.08, 110);
  scene.background = new T.Color(0x060615);
  scene.fog = new T.FogExp2(0x0e0927, 0.017);
  const V = (...args) => new T.Vector3(...args);
  const matte = (color) => new T.MeshStandardMaterial({ color, roughness: 0.58 });
  const neon = (color) => new T.MeshBasicMaterial({ color });
  function mesh(geo, mat, x, y, z, parent = scene) {
    const obj = new T.Mesh(geo, mat);
    obj.position.set(x, y, z);
    parent.add(obj);
    return obj;
  }
  const cube = new T.BoxGeometry();
  function box(w, h, d, mat, x, y, z, parent) {
    const obj = mesh(cube, mat, x, y, z, parent);
    obj.scale.set(w, h, d);
    return obj;
  }
  function light(color, power, x, y, z) {
    const l = new T.PointLight(color, power, 24, 1.5);
    l.position.set(x, y, z);
    scene.add(l);
  }
  scene.add(new T.HemisphereLight(0xebe7ff, 0x5036ac, 1.45));
  light(0xff468b, 70, 0, 5, -4);
  light(0x997aff, 80, 0, 9, 4);
  for (const side of [-1, 1]) light(0x416cff, 45, side * 7, 4, 3);
  const ink = matte(0x100e24),
    trim = matte(0x2a2445),
    dark = matte(0x171427);
  const edge = neon(0xffb0b5),
    lilac = neon(0x8b7eff),
    blue = neon(0x4239a0);
  const beams = [];
  // Two pools of light follow the outer beams above the stepped seating.
  const bounce = [-1, 1].map(() => {
    const lamp = new T.PointLight(0xad80ff, 4, 4.5, 1.6);
    scene.add(lamp);
    return lamp;
  });
  const screen = document.createElement('canvas');
  screen.width = 1600;
  screen.height = 640;
  const ctx = screen.getContext('2d');
  const sky = ctx.createRadialGradient(800, 375, 15, 800, 320, 795);
  ['#ffba81', '#ff4665', '#981679', '#381487', '#0a0835'].forEach((c, i) =>
    sky.addColorStop(i / 4, c),
  );
  ctx.fillStyle = sky;
  ctx.fillRect(0, 0, 1600, 640);
  for (let i = 0; i < 1100; i++) {
    ctx.fillStyle = 'rgba(250,211,255,' + Math.random() * 0.8 + ')';
    ctx.fillRect(Math.random() * 1600, Math.random() * 550, 2, 2);
  }
  for (let i = 0; i < 15; i++) {
    ctx.strokeStyle = 'rgba(255,181,219,.34)';
    ctx.beginPath();
    ctx.arc(800, 337, 238 + i * 19, 0, Math.PI * 2);
    ctx.stroke();
  }
  const sun = ctx.createLinearGradient(0, 90, 0, 450);
  sun.addColorStop(0, '#fff7ba');
  sun.addColorStop(0.45, '#ffac59');
  sun.addColorStop(1, '#ff2475');
  ctx.fillStyle = sun;
  ctx.beginPath();
  ctx.arc(800, 327, 219, 0, 7);
  ctx.fill();
  for (let n = 0; n < 42; n++) {
    ctx.beginPath();
    for (let x = 0; x <= 1600; x += 4) {
      const y = 395 + Math.sin(x * 0.009 + n * 0.05) * 45 + 80 * Math.cos(x * 0.005) + n * 6;
      ctx.lineTo(x, y);
    }
    ctx.lineTo(1600, 650);
    ctx.lineTo(0, 650);
    ctx.fillStyle = '#190c4a';
    ctx.fill();
    ctx.strokeStyle = 'hsl(' + (290 - n) + ',90%,' + (69 - n) + '%)';
    ctx.lineWidth = 1.8;
    ctx.stroke();
  }
  ctx.fillStyle = 'white';
  ctx.textAlign = 'center';
  ctx.shadowColor = '#280039';
  ctx.shadowBlur = 26;
  ctx.font = 'italic bold 155px Georgia';
  ctx.fillText('Ночной импульс', 800, 365);
  ctx.font = 'bold 29px Arial';
  ctx.fillText('Р И Т М     ×     L I V E', 800, 444);
  const texture = new T.CanvasTexture(screen);
  texture.colorSpace = T.SRGBColorSpace;
  mesh(new T.PlaneGeometry(13, 5.2), new T.MeshBasicMaterial({ map: texture }), 0, 3.35, -5.4);
  box(20, 1, 5, ink, 0, -0.03, -3.45);
  box(20, 0.045, 0.05, edge, 0, 0.44, -0.93);
  box(20, 0.055, 0.05, blue, 0, 0.16, -0.93);
  box(28, 15, 0.2, ink, 0, 5, -5.7);
  box(22, 0.3, 25, ink, 0, -0.21, 5);
  // A small jazz ensemble on the stage.
  const brass = new T.MeshStandardMaterial({
    color: 0xffbe58,
    metalness: 0.36,
    roughness: 0.26,
    emissive: 0x673511,
  });
  const steel = matte(0xaba7c0),
    ivory = matte(0xffeee4);
  function tube(r, h, mat, x, y, z) {
    return mesh(new T.CylinderGeometry(r, r, h, 22), mat, x, y, z);
  }
  function stand(x, z, height) {
    tube(0.024, height, steel, x, 0.48 + height / 2, z);
    tube(0.22, 0.04, ink, x, 0.5, z);
  }
  stand(0, -1.8, 1.61);
  tube(0.055, 0.25, steel, 0, 2.12, -1.8).rotation.z = 1.2;
  mesh(new T.SphereGeometry(0.086, 14, 10), ink, -0.12, 2.16, -1.8);
  const piano = new T.Group();
  scene.add(piano);
  piano.position.set(-3.6, 0.48, -2.9);
  piano.rotation.y = 0.42;
  box(2.5, 0.42, 1.25, ink, 0, 0.92, 0, piano);
  box(1.32, 0.42, 0.96, ink, -0.59, 0.92, -1, piano);
  for (const [x, z] of [
    [-1, 0.44],
    [1, 0.44],
    [-0.6, -1.1],
  ]) {
    box(0.105, 0.8, 0.105, ink, x, 0.4, z, piano);
    box(0.11, 0.07, 0.11, brass, x, 0.06, z, piano);
  }
  box(2.46, 0.07, 1.4, ink, -0.16, 1.63, 0, piano).rotation.z = 0.39;
  box(0.04, 0.81, 0.04, brass, 0.55, 1.53, 0.52, piano);
  for (let k = 0; k < 36; k++) {
    box(0.06, 0.04, 0.24, ivory, k * 0.063 - 1.1, 0.94, 0.72, piano);
    if (![2, 6].includes(k % 7)) box(0.03, 0.05, 0.12, ink, k * 0.063 - 1.07, 0.98, 0.68, piano);
  }
  tube(0.55, 0.5, ink, 3.3, 1.05, -2.9).rotation.x = Math.PI / 2;
  tube(0.48, 0.03, ivory, 3.3, 1.05, -2.63).rotation.x = Math.PI / 2;
  for (const x of [2.79, 3.8, 4.3]) {
    stand(x, -3.2, 1.07);
    tube(0.3, 0.33, brass, x, 1.54, -3.2);
    tube(0.31, 0.05, steel, x, 1.73, -3.2);
  }
  for (const x of [2.2, 4.6]) {
    stand(x, -3.56, 1.78);
    tube(0.48, 0.035, brass, x, 2.28, -3.56).rotation.z = x > 4 ? 0.16 : -0.16;
  }
  for (const side of [-1, 1]) {
    box(0.4, 14, 30, ink, side * 10, 5, 5);
    for (let i = 0; i < 21; i++) {
      box(0.45, 10, 0.6, trim, side * 9.9, 3, i - 5);
      box(0.02, 0.045, 0.46, lilac, side * 9.65, 1 + i * 0.14, i - 5);
    }
    for (let i = 0; i < 9; i++) {
      const x = side * (6.7 + i * 0.32);
      box(0.09, 5 - i * 0.24, 0.15, i % 2 ? blue : lilac, x, 3, -5.2);
    }
    for (let i = 0; i < 3; i++) {
      box(0.75, 0.62, 0.7, dark, side * 6.9, 0.8 + i * 0.62, -2.2);
      mesh(new T.CircleGeometry(0.24, 28), ink, side * 6.9, 0.8 + i * 0.62, -1.84);
    }
    for (let i = 0; i < 3; i++) {
      const geo = new T.ConeGeometry(1.35, 1, 30, 1, true);
      geo.translate(0, -0.5, 0);
      const mat = new T.ShaderMaterial({
        transparent: true,
        depthWrite: false,
        blending: T.AdditiveBlending,
        uniforms: { tint: { value: new T.Color(i === 1 ? 0xff62b1 : 0x9784ff) } },
        vertexShader:
          'varying vec2 v; void main(){v=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',
        fragmentShader:
          'varying vec2 v; uniform vec3 tint;void main(){gl_FragColor=vec4(tint,0.40*pow(v.y,1.4)*(0.92+0.08*cos(v.x*75.398)));}',
      });
      const b = mesh(geo, mat, side * (3.8 + i * 2.1), 6.4, -4.7);
      beams.push({ b, i, side });
      mesh(new T.SphereGeometry(0.13, 12, 10), neon(0xfffaff), ...b.position.toArray());
    }
  }
  // Reusable bevelled upholstery, separate cushions and armrests.
  function cushion(w, h, d, r) {
    const s = new T.Shape();
    const x = w / 2,
      y = h / 2;
    s.moveTo(-x + r, -y);
    s.lineTo(x - r, -y);
    s.quadraticCurveTo(x, -y, x, -y + r);
    s.lineTo(x, y - r);
    s.quadraticCurveTo(x, y, x - r, y);
    s.lineTo(-x + r, y);
    s.quadraticCurveTo(-x, y, -x, y - r);
    s.lineTo(-x, -y + r);
    s.quadraticCurveTo(-x, -y, -x + r, -y);
    return new T.ExtrudeGeometry(s, {
      depth: d,
      bevelSize: 0.038,
      bevelThickness: 0.04,
      bevelSegments: 2,
      curveSegments: 3,
    }).center();
  }
  const back = cushion(0.83, 0.78, 0.14, 0.14),
    pad = cushion(0.8, 0.69, 0.1, 0.1);

  // All chairs share the same geometry. A seat's instance index is its ID minus one.
  function batch(geometry, material, count = 100) {
    const obj = new T.InstancedMesh(geometry, material, count);
    scene.add(obj);
    return obj;
  }
  const temp = new T.Object3D();
  function place(batch, index, x, y, z, w = 1, h = 1, d = 1, pitch = 0) {
    temp.position.set(x, y, z);
    temp.rotation.set(pitch, 0, 0);
    temp.scale.set(w, h, d);
    temp.updateMatrix();
    batch.setMatrixAt(index, temp.matrix);
  }
  const fabric = matte(0xffffff),
    backs = batch(back, fabric),
    seats = batch(pad, fabric);
  const armrests = batch(cube, trim, 200),
    legs = batch(cube, ink),
    stripes = batch(cube, neon(0xffffff));
  const hits = batch(cube, ink),
    positions = [];
  hits.visible = false;
  const floor = matte(0x171329);
  const labelCanvas = document.createElement('canvas');
  labelCanvas.width = 1200;
  labelCanvas.height = 700;
  const labels = labelCanvas.getContext('2d');
  labels.font = 'bold 52px Arial';
  labels.textAlign = 'center';
  labels.fillStyle = '#ffffff';
  const vertices = [],
    uv = [],
    indices = [];
  for (let row = 0; row < 10; row++) {
    const z = 0.52 + row * 1.25,
      h = row * 0.22;
    box(20, h + 0.12, 1.25, floor, 0, h / 2 - 0.06, z);
    box(1.08, 0.024, 0.04, lilac, 0, h + 0.016, z - 0.54);
    for (const side of [-1, 1]) {
      box(0.78, 0.024, 0.04, edge, side * 6.52, h + 0.016, z - 0.54);
      box(0.065, 0.022, 1.25, blue, side * 7.18, h + 0.018, z);
    }
    for (let col = 0; col < 10; col++) {
      const i = row * 10 + col,
        x = (col - 4.5) * 1.09 + (col < 5 ? -0.57 : 0.57);
      positions.push(V(x, h, z));
      place(backs, i, x, h + 0.91, z + 0.34, 1, 1, 1, 0.13);
      place(seats, i, x, h + 0.48, z - 0.09, 1, 1, 1, -Math.PI / 2);
      place(legs, i, x, h + 0.21, z + 0.08, 0.57, 0.4, 0.45);
      place(armrests, i * 2, x - 0.47, h + 0.655, z, 0.105, 0.19, 0.81);
      place(armrests, i * 2 + 1, x + 0.47, h + 0.655, z, 0.105, 0.19, 0.81);
      place(stripes, i, x, h + 1.27, z + 0.51, 0.56, 0.032, 0.024);
      place(hits, i, x, h + 1.01, z + 0.39, 1.04, 0.68, 0.17);
      labels.fillText(String(i + 1), col * 120 + 60, row * 70 + 54);
      for (const [u, v] of [
        [0, 0],
        [1, 0],
        [1, 1],
        [0, 1],
      ]) {
        vertices.push(
          x + (u - 0.5) * 0.65,
          h + 1.06 + (v - 0.5) * 0.40,
          z + 0.493 + (v - 0.5) * 0.05,
        );
        uv.push((col + u) / 10, 1 - (row + 1 - v) / 10);
      }
      const n = i * 4;
      indices.push(n, n + 1, n + 2, n, n + 2, n + 3);
    }
  }
  const numbers = new T.BufferGeometry();
  numbers.setAttribute('position', new T.Float32BufferAttribute(vertices, 3));
  numbers.setAttribute('uv', new T.Float32BufferAttribute(uv, 2));
  numbers.setIndex(indices);
  const plaque = mesh(
    numbers,
    new T.MeshBasicMaterial({
      map: new T.CanvasTexture(labelCanvas),
      transparent: true,
      depthWrite: false,
    }),
    0,
    0,
    0,
  );

  const colors = [0x7051d9, 0x262638, 0xc8ff63, 0xb39bff].map((c) => new T.Color(c));
  colors[2].multiplyScalar(2.7);
  const piping = [0xbcafff, 0x484459, 0xf0ffb1, 0xffffff].map((c) => new T.Color(c));
  let selected = null,
    hover = null,
    available = new Set(),
    allowPick = false,
    preview = false,
    paused = true,
    moving = false;
  let visible = true,
    animateLights = true,
    yaw = 0,
    pitch = 0,
    drag = null,
    handle,
    last = 0,
    elapsed = 0;
  let dirty = true;
  function repaint() {
    for (let i = 0; i < 100; i++) {
      const id = i + 1;
      const k = id === selected ? 2 : !available.has(id) ? 1 : id === hover ? 3 : 0;
      backs.setColorAt(i, colors[k]);
      seats.setColorAt(i, colors[k]);
      stripes.setColorAt(i, piping[k]);
    }
    for (const item of [backs, seats, stripes]) item.instanceColor.needsUpdate = true;
    dirty = true;
    wake();
  }

  const destination = V(),
    target = V(),
    focus = V(),
    down = V(0, -1, 0),
    dir = V();
  let fov = 45,
    initial = true;
  function configure() {
    const aspect = camera.aspect;
    const view = preview && positions[selected - 1];
    if (view) {
      destination.copy(view).add(V(0, 1.48, -0.07));
      target.set(0, 3.04, -5.25);
      fov = Math.min(102, Math.max(63, 84 / aspect));
    } else {
      // Frame the screen and the nearest row, including the outer armrests on narrow devices.
      const y = 17.5,
        z = 23.5;
      const top = Math.atan2(y - 6.62, z + 5.4);
      const bottom = Math.atan2(y - 2.05, z - 12.36);
      const theta = (top + bottom) / 2;
      destination.set(0, y, z);
      target.set(0, y - 19 * Math.sin(theta), z - 19 * Math.cos(theta));
      const nearest = (z - 12.36) * Math.cos(theta) + (y - 3.4) * Math.sin(theta);
      fov = T.MathUtils.radToDeg(
        Math.max((bottom - top) * 1.08, 2 * Math.atan(6.46 / (aspect * nearest))),
      );
    }
    moving = true;
    if (initial) {
      camera.position.copy(destination);
      focus.copy(target);
      camera.fov = fov;
      if (animateLights) {
        camera.position.x = -1.4;
        camera.position.y += 1.65;
        camera.position.z += 1.25;
      }
      initial = false;
    }
    dirty = true;
    wake();
  }
  function resize() {
    const w = canvas.clientWidth,
      h = canvas.clientHeight;
    if (!w || !h || paused) return;
    renderer.setPixelRatio(Math.min(devicePixelRatio, 1.6, Math.sqrt(2100000 / (w * h))));
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    configure();
  }
  const pointer = new T.Vector2(),
    ray = new T.Raycaster();
  function pick(e) {
    const rect = canvas.getBoundingClientRect();
    pointer.set(
      (2 * (e.clientX - rect.left)) / rect.width - 1,
      1 - (2 * (e.clientY - rect.top)) / rect.height,
    );
    ray.setFromCamera(pointer, camera);
    const found = ray.intersectObject(hits, false)[0];
    return found ? found.instanceId + 1 : null;
  }
  function clearHover() {
    hover = null;
    onHover(null);
    canvas.style.cursor = preview ? 'grab' : 'default';
    repaint();
  }
  canvas.addEventListener('pointerdown', (e) => {
    if (!preview) return;
    canvas.setPointerCapture(e.pointerId);
    drag = { x: e.clientX, y: e.clientY, yaw, pitch };
    canvas.style.cursor = 'grabbing';
  });
  canvas.addEventListener('lostpointercapture', () => {
    drag = null;
    clearHover();
  });
  canvas.addEventListener('pointermove', (e) => {
    if (preview) {
      if (drag) {
        yaw = T.MathUtils.clamp(drag.yaw + (e.clientX - drag.x) * 0.004, -1.25, 1.25);
        pitch = T.MathUtils.clamp(drag.pitch + (e.clientY - drag.y) * 0.004, -0.52, 0.68);
        dirty = true;
        wake();
      }
      return;
    }
    if (e.pointerType === 'touch') return;
    const id = pick(e);
    if (hover === id) return;
    hover = id;
    canvas.style.cursor = !id ? 'default' : allowPick && available.has(id) ? 'pointer' : 'not-allowed';
    onHover(id);
    repaint();
  });
  canvas.addEventListener('pointerleave', clearHover);
  canvas.addEventListener('click', (e) => {
    if (preview || paused) return;
    const id = pick(e);
    if (id && allowPick && available.has(id)) choose(id);
  });
  canvas.addEventListener('webglcontextlost', () => {
    paused = true;
    onFailure();
  });
  function wake() {
    if (!paused && visible && !document.hidden && !handle) handle = requestAnimationFrame(frame);
  }
  function frame(now) {
    handle = 0;
    if (paused || !visible || document.hidden) return;
    if (!moving && !dirty && !animateLights) return;
    if (now - last < 32 && !dirty) {
      wake();
      return;
    }
    const dt = Math.min(0.07, (now - last) / 1000);
    last = now;
    if (moving) {
      const k = animateLights ? 1 - Math.exp(-dt * 6) : 1;
      camera.position.lerp(destination, k);
      focus.lerp(target, k);
      camera.fov += (fov - camera.fov) * k;
      moving =
        camera.position.distanceTo(destination) > 0.003 || Math.abs(camera.fov - fov) > 0.003;
    }
    camera.lookAt(focus);
    if (preview) {
      camera.rotateY(yaw);
      camera.rotateX(pitch);
    }
    camera.updateProjectionMatrix();
    if (animateLights) elapsed += dt;
    for (const { b, i, side } of beams) {
      dir
        .set(side * (i * 2.4 + 2 * Math.sin(elapsed * 0.61 + i)), -0.1, 2 + i * 1.8)
        .sub(b.position);
      if (i === 2) {
        const lamp = bounce[side < 0 ? 0 : 1];
        lamp.position.copy(b.position).add(dir);
        lamp.position.y = 2.6;
        lamp.intensity = 4 + Math.sin(elapsed * 1.4 + side);
      }
      b.scale.y = dir.length();
      b.quaternion.setFromUnitVectors(down, dir.normalize());
    }
    renderer.render(scene, camera);
    dirty = false;
    if (animateLights || moving) wake();
  }
  const sizes = new ResizeObserver(resize);
  sizes.observe(canvas);
  const intersection = new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting;
    dirty = true;
    wake();
  });
  intersection.observe(canvas);
  document.addEventListener('visibilitychange', wake);
  return {
    set({ ids, chosen, fromSeat, hidden, animate, selectable }) {
      const changed = paused !== hidden || preview !== fromSeat || selected !== chosen;
      paused = hidden;
      animateLights = animate;
      available = ids;
      allowPick = selectable;
      selected = chosen;
      preview = fromSeat;
      if (changed) {
        yaw = 0;
        pitch = 0;
        drag = null;
        canvas.style.touchAction = preview ? 'none' : 'pan-y';
        plaque.visible = !preview;
        clearHover();
        resize();
      } else repaint();
    },
  };
}
