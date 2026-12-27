import test from 'node:test';
import assert from 'node:assert/strict';
import {
  normalizeBoxes, boxesToEditor, editorToBoxes, parseAnnotationJson,
  validateEditorBoxes, clampBox, fileStem, formatBytes, labelColor,
} from '../src/components/vision/sampleUtils.js';

test('normalize boxes supports array/object/json', () => {
  assert.equal(normalizeBoxes('{"boxes":[{"label":"a","box":{"x":1,"y":2,"width":3,"height":4}}]}').length, 1);
  assert.deepEqual(normalizeBoxes(null), []);
});

test('editor conversion keeps uppercase VOC/API fields', () => {
  const boxes = boxesToEditor([{ Label: 'NG', Score: 0.9, Box: { X: 1, Y: 2, Width: 3, Height: 4 } }]);
  assert.equal(boxes[0].label, 'NG');
  assert.deepEqual(boxes[0].box, { x: 1, y: 2, width: 3, height: 4 });
  assert.equal(editorToBoxes(boxes)[0].box.width, 3);
});

test('annotation JSON validation reports invalid input', () => {
  assert.match(parseAnnotationJson('{').error, /JSON/);
  assert.match(parseAnnotationJson('{}').error, /数组/);
  assert.equal(parseAnnotationJson('[{"label":"a","box":{"x":0,"y":0,"width":2,"height":2}}]').error, '');
  assert.match(validateEditorBoxes([{ label: 'a', box: { x: 0, y: 0, width: 0, height: 2 } }]), /宽高/);
  assert.match(validateEditorBoxes([{ label: 'a', box: { x: 8, y: 0, width: 4, height: 2 } }], 10, 10), /超出/);
});

test('clamp, stem, bytes, label color helpers', () => {
  assert.deepEqual(clampBox({ x: -2, y: 9, width: 20, height: 20 }, 10, 10), { x: 0, y: 0, width: 10, height: 10 });
  assert.equal(fileStem('a/b/Photo.JPG'), 'photo');
  assert.equal(formatBytes(1024), '1.0 KB');
  assert.match(labelColor('a'), /^#/);
});
