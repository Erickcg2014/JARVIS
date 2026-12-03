import { Component, signal, output } from '@angular/core';
import { RouterLink, RouterLinkActive } from '@angular/router';
import { CommonModule } from '@angular/common';

interface NavItem {
  path: string;
  icon: string;
  label: string;
}

@Component({
  selector: 'app-sidebar',
  standalone: true,
  imports: [RouterLink, RouterLinkActive, CommonModule],
  templateUrl: './sidebar.component.html',
  styleUrls: ['./sidebar.component.scss'],
})
export class SidebarComponent {
  // Colapsado POR DEFECTO
  collapsed = signal(true);

  // Emite true cuando está expandido, false cuando está colapsado
  sidebarToggled = output<boolean>();

  nav: NavItem[] = [
    { path: '/',          icon: '◎', label: 'Jarvis'    },
    { path: '/semana',    icon: '▤', label: 'Semana'    },
    { path: '/estudio',   icon: '✎', label: 'Estudio'   },
    { path: '/objetivos', icon: '◆', label: 'Objetivos' },
    { path: '/calendar', icon: '▦', label: 'Agenda'   },
    { path: '/tasks',    icon: '✓', label: 'Tareas'   },
    { path: '/habits',   icon: '↺', label: 'Hábitos'  },
    { path: '/notes',    icon: '◈', label: 'Notas'    },
    { path: '/readings', icon: '✦', label: 'Lecturas' },
  ];

  toggle() {
    this.collapsed.update(v => !v);
    this.sidebarToggled.emit(!this.collapsed());
  }
}
