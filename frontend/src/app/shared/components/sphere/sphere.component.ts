import {
  Component,
  ElementRef,
  ViewChild,
  OnDestroy,
  AfterViewInit,
  input,
  effect,
  computed,
} from '@angular/core';

export type SphereState = 'idle' | 'listening' | 'thinking' | 'speaking';

interface Particle {
  angle: number;
  radius: number; // relativo a R
  speed: number;
  size: number;
  alpha: number;
}

const PALETTES: Record<SphereState, string[]> = {
  idle: ['#1a3a5c', '#2a5a8c', '#3a7abc', '#5b9fd4', '#9fd2f5'],
  listening: ['#14462a', '#1f7a45', '#2eaa62', '#4eca8b', '#9ef0c2'],
  thinking: ['#341a5c', '#55308c', '#7a45bc', '#a06ae0', '#d2a8ff'],
  speaking: ['#16386c', '#2556ac', '#3a7aec', '#62a6ff', '#b3d6ff'],
};

@Component({
  selector: 'app-sphere',
  standalone: true,
  template: `
    <div
      class="sphere-root"
      [class]="'st-' + state()"
      [style.width.px]="outer()"
      [style.height.px]="outer()"
    >
      @if (hud()) {
        <svg class="hud" viewBox="0 0 200 200" aria-hidden="true">
          <!-- Anillo de marcas -->
          <g class="ring ring-ticks">
            @for (t of ticks; track t) {
              <line
                [attr.x1]="100"
                y1="4"
                [attr.x2]="100"
                [attr.y2]="t % 5 === 0 ? 11 : 8"
                [attr.transform]="'rotate(' + t * 6 + ' 100 100)'"
              />
            }
          </g>
          <!-- Arcos segmentados -->
          <circle class="ring ring-arc-a" cx="100" cy="100" r="88" />
          <circle class="ring ring-arc-b" cx="100" cy="100" r="82" />
          <!-- Anillo fino -->
          <circle class="ring ring-thin" cx="100" cy="100" r="94" />
        </svg>
      }
      <canvas
        #cv
        class="cv"
        [style.width.px]="size()"
        [style.height.px]="size()"
      ></canvas>
    </div>
  `,
  styleUrls: ['./sphere.component.scss'],
})
export class SphereComponent implements AfterViewInit, OnDestroy {
  state = input<SphereState>('idle');
  size = input<number>(320);
  hud = input<boolean>(true);

  /** El contenedor es más grande que la esfera para dejar espacio al HUD */
  outer = computed(() => Math.round(this.size() * (this.hud() ? 1.32 : 1.1)));

  ticks = Array.from({ length: 60 }, (_, i) => i);

  @ViewChild('cv', { static: true }) cv!: ElementRef<HTMLCanvasElement>;

  private ctx!: CanvasRenderingContext2D;
  private animId = 0;
  private t = 0;
  private particles: Particle[] = [];
  private energy = 0; // transición suave entre estados

  constructor() {
    // Re-dimensiona el canvas cuando cambia el tamaño
    effect(() => this.resize(this.size()));
  }

  ngAfterViewInit() {
    this.ctx = this.cv.nativeElement.getContext('2d')!;
    this.resize(this.size());
    this.particles = Array.from({ length: 46 }, () => ({
      angle: Math.random() * Math.PI * 2,
      radius: 1.08 + Math.random() * 0.32,
      speed: (0.002 + Math.random() * 0.006) * (Math.random() < 0.5 ? 1 : -1),
      size: 0.6 + Math.random() * 1.6,
      alpha: 0.25 + Math.random() * 0.6,
    }));
    this.loop();
  }

  ngOnDestroy() {
    cancelAnimationFrame(this.animId);
  }

  private resize(size: number) {
    const canvas = this.cv?.nativeElement;
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = size * dpr;
    canvas.height = size * dpr;
    canvas.getContext('2d')!.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  private loop = () => {
    const ctx = this.ctx;
    const S = this.size();
    const st = this.state();
    const pal = PALETTES[st];

    // Energía objetivo según estado
    const target = st === 'idle' ? 0 : st === 'thinking' ? 0.6 : 1;
    this.energy += (target - this.energy) * 0.05;
    const speed = 0.01 + this.energy * 0.018;
    this.t += speed;

    const cx = S / 2,
      cy = S / 2;
    const R = S * 0.34;
    const lw = S / 220;

    ctx.clearRect(0, 0, S, S);

    // Halo
    const halo = ctx.createRadialGradient(cx, cy, R * 0.4, cx, cy, R * 1.5);
    halo.addColorStop(0, pal[3] + '30');
    halo.addColorStop(0.6, pal[2] + '12');
    halo.addColorStop(1, 'transparent');
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.arc(cx, cy, R * 1.5, 0, Math.PI * 2);
    ctx.fill();

    // Núcleo
    const core = ctx.createRadialGradient(
      cx - R * 0.25,
      cy - R * 0.3,
      R * 0.05,
      cx,
      cy,
      R,
    );
    core.addColorStop(0, pal[4] + '66');
    core.addColorStop(0.45, pal[2] + '40');
    core.addColorStop(1, pal[0] + '10');
    ctx.fillStyle = core;
    ctx.beginPath();
    ctx.arc(cx, cy, R * 0.92, 0, Math.PI * 2);
    ctx.fill();

    // Ondas de plasma (frecuencias enteras → trazo cerrado sin cortes)
    ctx.globalCompositeOperation = 'lighter';
    for (let layer = 0; layer < 7; layer++) {
      const phase = (layer / 7) * Math.PI * 2;
      const freq = 3 + layer;
      const amp = R * (0.05 + this.energy * 0.05) * (1 - layer * 0.08);
      const color = pal[layer % pal.length];
      const alpha = Math.round((0.55 - layer * 0.05) * 255)
        .toString(16)
        .padStart(2, '0');

      ctx.beginPath();
      for (let a = 0; a < Math.PI * 2; a += 0.02) {
        const w =
          Math.sin(a * freq + this.t * (1 + layer * 0.15) + phase) * amp +
          Math.cos(a * (freq + 1) - this.t * 0.7 + phase) * amp * 0.5;
        const r = R + w;
        const x = cx + Math.cos(a) * r;
        const y = cy + Math.sin(a) * r;
        a === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
      }
      ctx.closePath();
      ctx.strokeStyle = color + alpha;
      ctx.lineWidth = lw * (1.6 - layer * 0.15);
      ctx.stroke();
    }

    // Partículas en órbita
    for (const p of this.particles) {
      p.angle += p.speed * (1 + this.energy * 2);
      const wobble = Math.sin(this.t * 2 + p.angle * 3) * 0.02;
      const r = R * (p.radius + wobble);
      const x = cx + Math.cos(p.angle) * r;
      const y = cy + Math.sin(p.angle) * r * 0.96;
      ctx.beginPath();
      ctx.arc(x, y, p.size * lw, 0, Math.PI * 2);
      ctx.fillStyle =
        pal[4] +
        Math.round(p.alpha * 200)
          .toString(16)
          .padStart(2, '0');
      ctx.fill();
    }
    ctx.globalCompositeOperation = 'source-over';

    // Pulso exterior al escuchar / hablar
    if (this.energy > 0.05) {
      const pulse = (Math.sin(this.t * 5) + 1) / 2;
      ctx.beginPath();
      ctx.arc(cx, cy, R * (1.12 + pulse * 0.08), 0, Math.PI * 2);
      ctx.strokeStyle =
        pal[3] +
        Math.round(pulse * 110 * this.energy)
          .toString(16)
          .padStart(2, '0');
      ctx.lineWidth = lw * 1.4;
      ctx.stroke();
    }

    this.animId = requestAnimationFrame(this.loop);
  };
}
