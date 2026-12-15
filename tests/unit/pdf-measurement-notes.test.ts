import { describe, it, expect } from 'vitest';
import { resolvePdfMeasurementNote } from '../../src/modules/ui/pdf-export-inline';
import { renderReportTemplate } from '../../server/pdf/templates/report-template.js';
import { pdfRenderRequestSchema } from '../../server/pdf/schema.js';

describe('PDF measurement notes', () => {
  it('resolves scoped notes first and falls back to base viewId notes', () => {
    const notes = {
      'side::tab:tab-1|A3': 'A3 goes from the base of the seat\nto the back seam at L1',
      'side|E1': 'E1 wraps over the inside arm to the backrest',
      'front|A1': '   ',
    };

    expect(resolvePdfMeasurementNote(notes, 'side::tab:tab-1', 'side', 'A3')).toBe(
      'A3 goes from the base of the seat to the back seam at L1'
    );
    expect(resolvePdfMeasurementNote(notes, 'side::tab:tab-1', 'side', 'E1')).toBe(
      'E1 wraps over the inside arm to the backrest'
    );
    expect(resolvePdfMeasurementNote(notes, 'front::tab:tab-2', 'front', 'A1')).toBe('');
    expect(resolvePdfMeasurementNote(notes, 'front::tab:tab-2', 'front', 'MISSING')).toBe('');
  });

  it('truncates notes to 160 characters to satisfy the PDF schema', () => {
    const longNote = 'x'.repeat(240);
    const resolved = resolvePdfMeasurementNote({ 'front|A1': longNote }, 'front', 'front', 'A1');
    expect(resolved.length).toBe(160);

    const parsed = pdfRenderRequestSchema.safeParse({
      source: 'report',
      report: {
        projectName: 'Test Sofa',
        unit: 'inch',
        groups: [
          {
            title: 'Front Frame',
            mainImage: { title: 'Front Frame', src: 'data:image/jpeg;base64,abc' },
            mainMeasurements: [{ label: 'A1', value: '', note: resolved }],
          },
        ],
      },
    });
    expect(parsed.success).toBe(true);
  });

  it('renders measurement-note markup inside the modern PDF report template', () => {
    const html = renderReportTemplate({
      projectName: 'Claire Lafond - RH Classic English Arm Sofa',
      unit: 'inch',
      groups: [
        {
          title: 'Side Frame',
          mainImage: { title: 'Side Frame', src: 'data:image/jpeg;base64,abc' },
          mainMeasurements: [
            {
              label: 'A3',
              value: '',
              note: 'A3 goes from the base of the seat to the back seam at L1',
            },
          ],
        },
      ],
    });
    expect(html).toContain('class="measurement-note"');
    expect(html).toContain('A3 goes from the base of the seat to the back seam at L1');
  });
});
