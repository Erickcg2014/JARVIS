/**
 * Inicializa el canvas de estrellas de fondo.
 * Llama a initStars() en AppComponent.ngOnInit() después de que el DOM esté listo.
 */
export function initStars() {
  const canvas = document.getElementById('stars-canvas') as HTMLCanvasElement;
  if (!canvas) return;

  const ctx = canvas.getContext('2d');
  if (!ctx) return;

  let animId: number;

  interface Star {
    x: number;
    y: number;
    r: number;
    alpha: number;
    speed: number;
    twinkle: number;
  }

  let stars: Star[] = [];

  function resize() {
    canvas.width = window.innerWidth;
    canvas.height = window.innerHeight;
    createStars();
  }

  function createStars() {
    stars = [];
    const count = Math.floor((canvas.width * canvas.height) / 6000);
    for (let i = 0; i < count; i++) {
      stars.push({
        x: Math.random() * canvas.width,
        y: Math.random() * canvas.height,
        r: Math.random() * 1.2 + 0.2,
        alpha: Math.random() * 0.6 + 0.2,
        speed: Math.random() * 0.3 + 0.05,
        twinkle: Math.random() * Math.PI * 2,
      });
    }
  }

  function draw(t: number) {
    ctx!.clearRect(0, 0, canvas.width, canvas.height);

    for (const s of stars) {
      s.twinkle += s.speed * 0.02;
      const a = s.alpha * (0.7 + 0.3 * Math.sin(s.twinkle));

      ctx!.beginPath();
      ctx!.arc(s.x, s.y, s.r, 0, Math.PI * 2);
      ctx!.fillStyle = `rgba(200, 210, 240, ${a})`;
      ctx!.fill();
    }

    animId = requestAnimationFrame(draw);
  }

  window.addEventListener('resize', resize);
  resize();
  animId = requestAnimationFrame(draw);

  // Retorna función de limpieza
  return () => {
    cancelAnimationFrame(animId);
    window.removeEventListener('resize', resize);
  };
}
