import { describe, expect, it } from 'vitest';
import { askEnvValues, renderAskEnv } from '../components/management/docker.js';

describe('install window: values an app needs before it starts (ask_env)', () => {
  it('asks for each name as a hidden field and hands back only what was typed', () => {
    const mount = document.createElement('div');
    renderAskEnv(mount, ['TUNNEL_TOKEN', 'bad name<img>']);
    const inputs = mount.querySelectorAll('input[data-ask-env]');
    expect(mount.hidden).toBe(false);
    expect(inputs.length).toBe(1);
    expect(/** @type {HTMLInputElement} */ (inputs[0]).type).toBe('password');
    expect(mount.textContent).toContain('TUNNEL_TOKEN');
    expect(mount.querySelector('img')).toBeNull();
    expect(askEnvValues(mount)).toEqual({});
    /** @type {HTMLInputElement} */ (inputs[0]).value = '  eyJ-token  ';
    expect(askEnvValues(mount)).toEqual({ TUNNEL_TOKEN: 'eyJ-token' });
  });

  it('shows nothing for an app that asks for nothing', () => {
    const mount = document.createElement('div');
    renderAskEnv(mount, undefined);
    expect(mount.hidden).toBe(true);
    expect(askEnvValues(mount)).toEqual({});
    expect(askEnvValues(null)).toEqual({});
  });
});
