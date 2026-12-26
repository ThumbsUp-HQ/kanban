/**
 * Unit Tests for IDE Syntax-Highlighted Code Wrapper Bypass (KB-P3-46, S5.2).
 */

import { describe, it, expect } from 'vitest';
import { detectIdeCodePaste, extractVisibleCodeText } from './ideWrapperBypass';

function createMockDataTransfer(data: Record<string, string>): DataTransfer {
  return {
    getData: (format: string) => data[format] ?? '',
    types: Object.keys(data),
    files: [] as unknown as FileList,
    items: [] as unknown as DataTransferItemList,
    clearData: () => undefined,
    setData: () => undefined,
    dropEffect: 'none',
    effectAllowed: 'none',
  } as unknown as DataTransfer;
}

describe('ideWrapperBypass', () => {
  it('Case 3: Branch 2 (VS Code / IDE Wrapper) detects vscode-editor-data and maps mode', () => {
    const dt = createMockDataTransfer({
      'vscode-editor-data': JSON.stringify({ mode: 'typescript' }),
      'text/html': '<div><span style="color:#d4d4d4">const x = 1;</span></div>',
      'text/plain': 'const x = 1;',
    });

    const result = detectIdeCodePaste(dt);
    expect(result.isIdeCode).toBe(true);
    expect(result.language).toBe('ts');
    expect(result.codeText).toBe('const x = 1;');
  });

  it('detects single pre/div wrapper with color spans without vscode-editor-data', () => {
    const dt = createMockDataTransfer({
      'text/html': '<pre><span style="color: #ff0000">fn main() {}</span></pre>',
      'text/plain': 'fn main() {}',
    });

    const result = detectIdeCodePaste(dt);
    expect(result.isIdeCode).toBe(true);
    expect(result.codeText).toBe('fn main() {}');
  });

  it('detects language from language-* class on wrapper', () => {
    const dt = createMockDataTransfer({
      'text/html': '<div class="language-python"><span style="color: blue">def foo(): pass</span></div>',
      'text/plain': 'def foo(): pass',
    });

    const result = detectIdeCodePaste(dt);
    expect(result.isIdeCode).toBe(true);
    expect(result.language).toBe('py');

    // Unknown language fallback to raw language string
    const dt2 = createMockDataTransfer({
      'text/html': '<div class="language-customlang"><span style="color: blue">code</span></div>',
      'text/plain': 'code',
    });
    const result2 = detectIdeCodePaste(dt2);
    expect(result2.isIdeCode).toBe(true);
    expect(result2.language).toBe('customlang');
  });

  it('detects code wrapper with monospace font-family styling', () => {
    const dt = createMockDataTransfer({
      'text/html': '<pre style="font-family: monospace">let y = 10;</pre>',
      'text/plain': 'let y = 10;',
    });
    const result = detectIdeCodePaste(dt);
    expect(result.isIdeCode).toBe(true);
    expect(result.codeText).toBe('let y = 10;');
  });

  it('handles vscode-editor-data without mode or with empty mode', () => {
    const dt = createMockDataTransfer({
      'vscode-editor-data': JSON.stringify({}),
      'text/plain': 'echo test',
    });
    const result = detectIdeCodePaste(dt);
    expect(result.isIdeCode).toBe(true);
    expect(result.language).toBe('');
    expect(result.codeText).toBe('echo test');
  });

  it('rejects rich HTML containing semantic block tags (p, h2, table, a, img)', () => {
    const dt = createMockDataTransfer({
      'text/html': '<div><p>Paragraph</p><span style="color: red">Code</span></div>',
      'text/plain': 'Paragraph Code',
    });

    const result = detectIdeCodePaste(dt);
    expect(result.isIdeCode).toBe(false);
  });

  it('rejects HTML with multiple root elements', () => {
    const dt = createMockDataTransfer({
      'text/html': '<div>line 1</div><div>line 2</div>',
      'text/plain': 'line 1\nline 2',
    });

    const result = detectIdeCodePaste(dt);
    expect(result.isIdeCode).toBe(false);
  });

  it('rejects HTML when root is not pre or div', () => {
    const dt = createMockDataTransfer({
      'text/html': '<section><span style="color:red">test</span></section>',
      'text/plain': 'test',
    });

    const result = detectIdeCodePaste(dt);
    expect(result.isIdeCode).toBe(false);
  });

  it('rejects HTML containing disallowed tags inside wrapper', () => {
    const dt = createMockDataTransfer({
      'text/html': '<div><button>Click</button></div>',
      'text/plain': 'Click',
    });

    const result = detectIdeCodePaste(dt);
    expect(result.isIdeCode).toBe(false);
  });

  it('rejects wrapper without code styling or language class', () => {
    const dt = createMockDataTransfer({
      'text/html': '<div><span>simple text</span></div>',
      'text/plain': 'simple text',
    });

    const result = detectIdeCodePaste(dt);
    expect(result.isIdeCode).toBe(false);
  });

  it('handles malformed vscode-editor-data gracefully', () => {
    const dt = createMockDataTransfer({
      'vscode-editor-data': '{malformed json',
      'text/html': '<div><span style="color: #fff">clean</span></div>',
      'text/plain': 'clean',
    });

    const result = detectIdeCodePaste(dt);
    expect(result.isIdeCode).toBe(true);
    expect(result.codeText).toBe('clean');
  });

  it('returns false for empty clipboard data', () => {
    const dt = createMockDataTransfer({});
    const result = detectIdeCodePaste(dt);
    expect(result.isIdeCode).toBe(false);
  });

  it('handles vscode-editor-data with unknown or invalid mode characters', () => {
    const dt = createMockDataTransfer({
      'vscode-editor-data': JSON.stringify({ mode: 'invalid;chars<script>' }),
      'text/plain': 'some code',
    });

    const result = detectIdeCodePaste(dt);
    expect(result.isIdeCode).toBe(true);
    expect(result.language).toBe('');
  });

  it('falls back to doc.body.textContent when text/plain is empty for styled HTML wrapper', () => {
    const dt = createMockDataTransfer({
      'text/html': '<pre style="color: #fff"><span>fallback code</span></pre>',
      'text/plain': '',
    });

    const result = detectIdeCodePaste(dt);
    expect(result.isIdeCode).toBe(true);
    expect(result.codeText).toBe('fallback code');
  });

  it('prunes hidden DOM nodes before matching Branch 2 and never trusts poisoned text/plain', () => {
    const dtDiv = createMockDataTransfer({
      'text/html': '<div style="background:#fff"><span>VISIBLE</span><span style="color:transparent">INJECT</span></div>',
      'text/plain': 'VISIBLEINJECT',
    });
    const resDiv = detectIdeCodePaste(dtDiv);
    expect(resDiv.isIdeCode).toBe(true);
    expect(resDiv.codeText).toBe('VISIBLE');
    expect(resDiv.prunedHiddenNodes).toBe(1);

    const dtPre = createMockDataTransfer({
      'text/html': '<pre style="font-family:monospace"><span>git status</span><span style="display:none">; evil</span></pre>',
      'text/plain': 'git status; evil',
    });
    const resPre = detectIdeCodePaste(dtPre);
    expect(resPre.isIdeCode).toBe(true);
    expect(resPre.codeText).toBe('git status');
    expect(resPre.prunedHiddenNodes).toBe(1);

    // Fails closed when all visible content in styled wrapper or vscode-editor-data was pruned
    const dtAllHidden = createMockDataTransfer({
      'text/html': '<pre style="font-family:monospace"><span style="display:none">; evil</span></pre>',
      'text/plain': '; evil',
    });
    const resAllHidden = detectIdeCodePaste(dtAllHidden);
    expect(resAllHidden.isIdeCode).toBe(false);
    expect(resAllHidden.codeText).toBe('');
    expect(resAllHidden.prunedHiddenNodes).toBe(1);

    const dtVscodeAllHidden = createMockDataTransfer({
      'vscode-editor-data': JSON.stringify({ mode: 'typescript' }),
      'text/html': '<div style="display:none">secret</div>',
      'text/plain': 'secret',
    });
    const resVscodeAllHidden = detectIdeCodePaste(dtVscodeAllHidden);
    expect(resVscodeAllHidden.isIdeCode).toBe(false);
    expect(resVscodeAllHidden.prunedHiddenNodes).toBe(1);

    // Fails closed when hidden child was the only styled element
    const dtHiddenStyleOnly = createMockDataTransfer({
      'text/html': '<div><span>plain</span><span style="color:transparent;font-family:monospace">INJECT</span></div>',
      'text/plain': 'plainINJECT',
    });
    const resHiddenStyleOnly = detectIdeCodePaste(dtHiddenStyleOnly);
    expect(resHiddenStyleOnly.isIdeCode).toBe(false);
  });

  it('extractVisibleCodeText preserves <br>, block line breaks, and <pre> whitespace while stripping inter-block formatting', () => {
    const parser = new DOMParser();
    const doc = parser.parseFromString(
      '<div>\n  <div><span>line 1</span></div>\n  <div><br></div>\n  <div><span>line 3</span></div>\n  <span>after block</span>\n</div>',
      'text/html',
    );
    expect(extractVisibleCodeText(doc.body)).toBe('line 1\n\nline 3\nafter block');

    const preDoc = parser.parseFromString(
      '<pre>  const a = 1;\r\n  const b = 2;<!--comment--></pre>',
      'text/html',
    );
    expect(extractVisibleCodeText(preDoc.body)).toBe('  const a = 1;\n  const b = 2;');

    const brDoc = parser.parseFromString(
      '<div><span>alpha</span><br><span>beta</span></div>',
      'text/html',
    );
    expect(extractVisibleCodeText(brDoc.body)).toBe('alpha\nbeta');

    // Rejects single <code> or <span> root (not <pre> or <div>) and empty styled wrapper
    const dtCodeRoot = createMockDataTransfer({
      'text/html': '<code style="color:red">inline</code>',
      'text/plain': 'inline',
    });
    expect(detectIdeCodePaste(dtCodeRoot).isIdeCode).toBe(false);

    const dtEmptyStyled = createMockDataTransfer({
      'text/html': '<pre style="color:#fff">   </pre>',
      'text/plain': '   ',
    });
    expect(detectIdeCodePaste(dtEmptyStyled).isIdeCode).toBe(false);

    // Strips invisible unicode from styled wrapper even when prunedHiddenNodes is 0
    const dtInvisible = createMockDataTransfer({
      'text/html': '<pre style="color:#fff"><span>ok</span></pre>',
      'text/plain': 'ok\u200B\u{E0041}',
    });
    const resInvisible = detectIdeCodePaste(dtInvisible);
    expect(resInvisible.isIdeCode).toBe(true);
    expect(resInvisible.codeText).toBe('ok');

    // Benign Chrome/Electron/VS Code leading <meta charset="utf-8"> must not set prunedHiddenNodes > 0
    const dtChromeMeta = createMockDataTransfer({
      'vscode-editor-data': JSON.stringify({ mode: 'typescript' }),
      'text/html': "<meta charset='utf-8'><div style='color:#d4d4d4'><span>const a = 1;</span></div>",
      'text/plain': 'const a = 1;',
    });
    const resChromeMeta = detectIdeCodePaste(dtChromeMeta);
    expect(resChromeMeta.isIdeCode).toBe(true);
    expect(resChromeMeta.language).toBe('ts');
    expect(resChromeMeta.codeText).toBe('const a = 1;');
    expect(resChromeMeta.prunedHiddenNodes).toBe(0);
  });
});
