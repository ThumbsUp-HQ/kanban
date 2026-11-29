/**
 * EntityStory Dev Route (/__dev/entity, KAN-566).
 * Interactive sandbox for <EntityAvatar> (sizes, shapes, fallback) and <EntityIconPicker>
 * (Letters, Emoji, Picture crop & SVG sanitization).
 */

import React, { useState, type JSX } from 'react';
import { EntityAvatar } from '../components/entity/EntityAvatar';
import {
  EntityIconPicker,
  type EntityIconPickerValue,
} from '../components/entity/EntityIconPicker';
import './EntityStory.css';

export function EntityStory(): JSX.Element {
  const [pickerValue, setPickerValue] = useState<EntityIconPickerValue>({
    iconType: 'letters',
    iconEmoji: null,
    imageBlob: null,
    imageFilename: null,
    previewUrl: null,
  });

  return (
    <div className="entity-story" data-testid="entity-story">
      <header className="entity-story__header">
        <h1>EntityAvatar &amp; EntityIconPicker Story</h1>
        <p>KAN-566: Shared Workspace/Project icon primitives with strict CSP and safe SVG/raster handling.</p>
      </header>

      <section className="entity-story__section" data-testid="entity-avatar-gallery">
        <h2>1. EntityAvatar Variants &amp; Image Error Fallback</h2>
        <div className="entity-story__avatar-row">
          <div className="entity-story__avatar-card">
            <EntityAvatar name="ThumbsUp Kanban" identifier="KAN" size="xl" testId="story-avatar-kan" />
            <span>Project KAN (KA)</span>
          </div>
          <div className="entity-story__avatar-card">
            <EntityAvatar name="General" size="xl" testId="story-avatar-general" />
            <span>Workspace General (GE)</span>
          </div>
          <div className="entity-story__avatar-card">
            <EntityAvatar
              name="Security Vault"
              identifier="SEC"
              iconType="emoji"
              iconEmoji="🛡️"
              size="xl"
              testId="story-avatar-emoji"
            />
            <span>Emoji Mode</span>
          </div>
          <div className="entity-story__avatar-card" data-testid="story-avatar-fallback-card">
            <EntityAvatar
              name="Broken Image Project"
              identifier="BRK"
              iconType="image"
              iconUrl="/__nonexistent-entity-icon-404.png"
              size="xl"
              testId="story-avatar-fallback"
            />
            <span>Image 404 Fallback (BR)</span>
          </div>
        </div>
      </section>

      <section className="entity-story__section" data-testid="entity-icon-picker-section">
        <h2>2. Interactive EntityIconPicker</h2>
        <div className="entity-story__picker-wrap">
          <EntityIconPicker
            entityKind="project"
            name="Platform Core"
            identifier="PLT"
            value={pickerValue}
            onChange={setPickerValue}
            testId="story-icon-picker"
          />
        </div>
      </section>
    </div>
  );
}
