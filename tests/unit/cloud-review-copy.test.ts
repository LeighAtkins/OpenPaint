import { afterEach, expect, it, vi } from 'vitest';
import { cloudSaveService } from '../../src/services/cloud/cloudSaveService';

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.removeItem('sb-review-auth-token');
  cloudSaveService.clearCurrentProject();
});

it.each([true, false])(
  'keeps the original active when verification succeeds or fails (%s)',
  async verified => {
    cloudSaveService.setCurrentProjectId('original');
    localStorage.setItem(
      'sb-review-auth-token',
      JSON.stringify({ access_token: 'test', user: { id: 'owner' } })
    );
    const original = {
      id: 'original',
      projectName: 'Seat',
      cloudProjectId: 'original',
      mosOverlays: { overlays: [{ supabaseId: 'original-overlay' }] },
    };
    const prior = structuredClone(original);
    let inserted: any;
    const request = vi.spyOn(globalThis, 'fetch').mockImplementation(async (_, init) => {
      if (init?.method === 'POST') inserted = JSON.parse(String(init.body));
      const row = { ...inserted, id: 'copy' };
      if (!verified && init?.method === 'GET') row.data = {};
      return Response.json([row]);
    });
    const result = await cloudSaveService.saveCopy('Reviewed seat', original);
    expect(result.success).toBe(verified);
    expect(request.mock.calls.map(([, init]) => init?.method)).toEqual(['POST', 'GET']);
    expect(inserted.data.projectName).toBe('Reviewed seat');
    expect(inserted.data).not.toHaveProperty('id');
    expect(inserted.data).not.toHaveProperty('cloudProjectId');
    expect(inserted.data.mosOverlays.overlays[0]).not.toHaveProperty('supabaseId');
    expect(cloudSaveService.getCurrentProjectId()).toBe('original');
    expect(original).toEqual(prior);
  }
);

it('rejects an unchanged name without writing', async () => {
  const request = vi.spyOn(globalThis, 'fetch');
  expect((await cloudSaveService.saveCopy(' Seat ', { projectName: 'Seat' })).success).toBe(false);
  expect(request).not.toHaveBeenCalled();
});
