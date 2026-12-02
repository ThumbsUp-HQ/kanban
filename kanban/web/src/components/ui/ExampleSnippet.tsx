import { useState } from 'react';
import './ExampleSnippet.css';

export interface ExampleSnippetProps {
  label?: string;
  value: string;
  inline?: boolean;
  copyable?: boolean;
  className?: string;
  testId?: string;
}

export function ExampleSnippet({
  label,
  value,
  inline = false,
  copyable = false,
  className = '',
  testId,
}: ExampleSnippetProps) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async (): Promise<void> => {
    try {
      if (typeof navigator !== 'undefined' && typeof navigator.clipboard.writeText === 'function') {
        await navigator.clipboard.writeText(value);
      }
      setCopied(true);
      window.setTimeout(() => {
        setCopied(false);
      }, 1500);
    } catch {
      setCopied(false);
    }
  };

  const classes = [
    'kb-example-snippet',
    inline ? 'kb-example-snippet--inline' : '',
    className,
  ]
    .filter(Boolean)
    .join(' ');

  const Wrapper = inline ? 'span' : 'div';

  return (
    <Wrapper className={classes} data-testid={testId}>
      <span className="kb-example-snippet__content">
        {label ? <span className="kb-example-snippet__label">{label}</span> : null}
        <code className="kb-example-snippet__code">{value}</code>
      </span>
      {copyable ? (
        <button
          type="button"
          className="kb-example-snippet__copy"
          onClick={() => void handleCopy()}
          aria-label={copied ? 'Copied example' : `Copy example ${value}`}
        >
          {copied ? 'Copied' : 'Copy'}
        </button>
      ) : null}
    </Wrapper>
  );
}
