import { Injectable } from '@angular/core';

@Injectable({ providedIn: 'root' })
export class NotificationService {
  private permissionGranted = false;

  async requestPermission(): Promise<boolean> {
    if (!('Notification' in window)) return false;

    if (Notification.permission === 'granted') {
      this.permissionGranted = true;
      return true;
    }

    if (Notification.permission !== 'denied') {
      const result = await Notification.requestPermission();
      this.permissionGranted = result === 'granted';
      return this.permissionGranted;
    }

    return false;
  }

  show(title: string, body: string, icon = '/icons/icon-192x192.png') {
    if (!this.permissionGranted && Notification.permission !== 'granted') {
      console.log(`📢 ${title}: ${body}`);
      return;
    }

    // 'renotify' eliminado — no está en el tipo estándar de TypeScript
    const n = new Notification(title, {
      body,
      icon,
      tag: 'jarvis',
    });

    setTimeout(() => n.close(), 8000);

    n.onclick = () => {
      window.focus();
      n.close();
    };
  }

  get isSupported(): boolean {
    return 'Notification' in window;
  }

  get currentPermission(): NotificationPermission {
    return 'Notification' in window ? Notification.permission : 'denied';
  }
}
