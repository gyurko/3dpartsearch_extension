
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { STLLoader } from "three/addons/loaders/STLLoader.js";
import { ThreeMFLoader } from "three/addons/loaders/3MFLoader.js";
import { OBJLoader } from "three/addons/loaders/OBJLoader.js";

let ctx = null;

function dispose() {
  if (!ctx) return;
  cancelAnimationFrame(ctx.raf);
  ctx.ro.disconnect();
  ctx.controls.dispose();
  ctx.scene.traverse(o => { o.geometry?.dispose(); [].concat(o.material || []).forEach(m => m.dispose()); });
  ctx.renderer.dispose();
  ctx.renderer.domElement.remove();
  ctx.hud.remove();
  ctx = null;
}

function parse(buf, name) {
  const ext = name.split(".").pop().toLowerCase();
  const mat = new THREE.MeshStandardMaterial({ color: 0xb8c4d6, metalness: 0.1, roughness: 0.55, flatShading: false });
  if (ext === "stl") {
    const g = new STLLoader().parse(buf);
    g.computeVertexNormals();
    const m = new THREE.Mesh(g, g.hasColors ? new THREE.MeshStandardMaterial({ vertexColors: true }) : mat);
    const grp = new THREE.Group(); grp.add(m); grp.rotation.x = -Math.PI / 2; return grp;   // Z-up → Y-up
  }
  if (ext === "3mf") {
    const grp = new ThreeMFLoader().parse(buf);
    grp.traverse(o => { if (o.isMesh && !o.material?.color) o.material = mat; });
    grp.rotation.x = -Math.PI / 2; return grp;
  }
  if (ext === "obj") {
    const grp = new OBJLoader().parse(new TextDecoder().decode(buf));
    grp.traverse(o => { if (o.isMesh) o.material = mat; });
    return grp;
  }
  throw new Error("Unsupported file type: " + ext);
}

function show(container, buf, name) {
  dispose();
  container.innerHTML = "";
  let obj;
  try { obj = parse(buf, name); }
  catch (e) { container.innerHTML = `<div class="dim">Couldn't parse ${name}: ${e.message}</div>`; return; }

  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.setClearColor(0x0b0d10);
  container.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  scene.add(new THREE.HemisphereLight(0xffffff, 0x334455, 1.1));
  const d1 = new THREE.DirectionalLight(0xffffff, 1.4); d1.position.set(1, 2, 1.5); scene.add(d1);
  const d2 = new THREE.DirectionalLight(0xffffff, 0.5); d2.position.set(-1.5, 0.5, -1); scene.add(d2);

  scene.add(obj);
  obj.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(obj);
  const size = box.getSize(new THREE.Vector3()), center = box.getCenter(new THREE.Vector3());
  obj.position.sub(new THREE.Vector3(center.x, box.min.y, center.z));   // sit on the bed, centered
  const r = Math.max(size.x, size.y, size.z) || 1;

  const grid = new THREE.GridHelper(r * 3, 30, 0x3a4150, 0x22272f); scene.add(grid);

  const camera = new THREE.PerspectiveCamera(40, 1, r / 1000, r * 100);
  camera.position.set(r * 1.3, r * 1.0, r * 1.6);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.target.set(0, size.y / 2, 0); controls.enableDamping = true; controls.update();

  const hud = document.createElement("div"); hud.className = "hud";
  // Model units are assumed to be mm (true for virtually all STL/3MF from these sites). Y-up here = Z in slicer.
  hud.textContent = `${name} · ${size.x.toFixed(1)} × ${size.z.toFixed(1)} × ${size.y.toFixed(1)} mm (X×Y×Z)`;
  container.appendChild(hud);

  const fit = () => {
    const w = container.clientWidth, h = container.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false); camera.aspect = w / h; camera.updateProjectionMatrix();
  };
  const ro = new ResizeObserver(fit); ro.observe(container); fit();

  ctx = { renderer, scene, controls, ro, hud, raf: 0 };
  const loop = () => { ctx.raf = requestAnimationFrame(loop); controls.update(); renderer.render(scene, camera); };
  loop();
}

window.Viewer = { show, dispose };
