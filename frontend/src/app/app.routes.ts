import { inject } from '@angular/core';
import { Router, Routes } from '@angular/router';
import { sesionActiva } from './core/conexion';

/** Sin sesión (versión desplegada) → pantalla de login. */
const conSesion = () => sesionActiva() || inject(Router).parseUrl('/login');

export const routes: Routes = [
  {
    path: 'login',
    loadComponent: () =>
      import('./pages/login/login.component').then((m) => m.LoginComponent),
  },
  {
    path: '',
    loadComponent: () =>
      import('./pages/home/home.component').then((m) => m.HomeComponent),
    canActivate: [conSesion],
  },
  {
    path: 'semana',
    loadComponent: () =>
      import('./pages/semana/semana.component').then((m) => m.SemanaComponent),
    canActivate: [conSesion],
  },
  {
    path: 'objetivos',
    loadComponent: () =>
      import('./pages/objetivos/objetivos.component').then(
        (m) => m.ObjetivosComponent,
      ),
    canActivate: [conSesion],
  },
  {
    path: 'calendar',
    loadComponent: () =>
      import('./pages/calendar/calendar.component').then(
        (m) => m.CalendarComponent,
      ),
    canActivate: [conSesion],
  },
  {
    path: 'tasks',
    loadComponent: () =>
      import('./pages/tasks/tasks.component').then((m) => m.TasksComponent),
    canActivate: [conSesion],
  },
  {
    path: 'habits',
    loadComponent: () =>
      import('./pages/habits/habits.component').then((m) => m.HabitsComponent),
    canActivate: [conSesion],
  },
  {
    path: 'notes',
    loadComponent: () =>
      import('./pages/notes/notes.component').then((m) => m.NotesComponent),
    canActivate: [conSesion],
  },
  {
    path: 'readings',
    loadComponent: () =>
      import('./pages/readings/readings.component').then(
        (m) => m.ReadingsComponent,
      ),
    canActivate: [conSesion],
  },
  { path: '**', redirectTo: '' },
];
