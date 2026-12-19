import re

import numpy as np


class BaseRecLabelDecode(object):
  """Convert between text-label and text-index"""

  def __init__(self, character_dict_path=None, use_space_char=False):
    self.beg_str = "sos"
    self.end_str = "eos"
    self.reverse = False
    self.character_str = []

    if character_dict_path is None:
      self.character_str = "0123456789abcdefghijklmnopqrstuvwxyz"
      dict_character = list(self.character_str)
    else:
      with open(character_dict_path, "rb") as fin:
        lines = fin.readlines()
        for line in lines:
          line = line.decode("utf-8").strip("\n").strip("\r\n")
          self.character_str.append(line)
      if use_space_char:
        self.character_str.append(" ")
      dict_character = list(self.character_str)
      if "arabic" in character_dict_path:
        self.reverse = True

    dict_character = self.add_special_char(dict_character)
    self.dict = {}
    for i, char in enumerate(dict_character):
      self.dict[char] = i
    self.character = dict_character

  @staticmethod
  def pred_reverse(pred):
    pred_re = []
    c_current = ""
    for c in pred:
      if not bool(re.search("[a-zA-Z0-9 :*./%+-]", c)):
        if c_current != "":
          pred_re.append(c_current)
        pred_re.append(c)
        c_current = ""
      else:
        c_current += c
    if c_current != "":
      pred_re.append(c_current)

    return "".join(pred_re[::-1])

  def add_special_char(self, dict_character):
    return dict_character

  def decode(self, text_index, text_prob=None, is_remove_duplicate=False):
    """convert text-index into text-label."""
    result_list = []
    ignored_tokens = self.get_ignored_tokens()
    batch_size = len(text_index)
    for batch_idx in range(batch_size):
      selection = np.ones(len(text_index[batch_idx]), dtype=bool)
      if is_remove_duplicate:
        selection[1:] = (
          text_index[batch_idx][1:] != text_index[batch_idx][:-1]
        )
      for ignored_token in ignored_tokens:
        selection &= text_index[batch_idx] != ignored_token

      char_list = [
        self.character[text_id]
        for text_id in text_index[batch_idx][selection]
      ]
      if text_prob is not None:
        conf_list = text_prob[batch_idx][selection]
      else:
        conf_list = [1] * len(selection)
      if len(conf_list) == 0:
        conf_list = [0]

      text = "".join(char_list)

      if self.reverse:  # for arabic rec
        text = self.pred_reverse(text)

      result_list.append((text, np.mean(conf_list).tolist()))
    return result_list

  def get_ignored_tokens(self):
    return [0]  # for ctc blank


class CTCLabelDecode(BaseRecLabelDecode):
  """Convert between text-label and text-index"""

  def __init__(
    self, character_dict_path=None, use_space_char=False, **kwargs
  ):
    super(CTCLabelDecode, self).__init__(
      character_dict_path, use_space_char
    )

  def __call__(self, preds, label=None, *args, **kwargs):
    if isinstance(preds, tuple) or isinstance(preds, list):
      preds = preds[-1]
    preds_idx = preds.argmax(axis=2)
    preds_prob = preds.max(axis=2)
    text = self.decode(preds_idx, preds_prob, is_remove_duplicate=True)
    if label is None:
      return text
    label = self.decode(label)
    return text, label

  def add_special_char(self, dict_character):
    dict_character = ["blank"] + dict_character
    return dict_character


class AttnLabelDecode(BaseRecLabelDecode):
  """Convert between text-label and text-index"""

  def __init__(
    self, character_dict_path=None, use_space_char=False, **kwargs
  ):
    super(AttnLabelDecode, self).__init__(
      character_dict_path, use_space_char
    )

  def add_special_char(self, dict_character):
    self.beg_str = "sos"
    self.end_str = "eos"
    dict_character = dict_character
    dict_character = [self.beg_str] + dict_character + [self.end_str]
    return dict_character

  def decode(self, text_index, text_prob=None, is_remove_duplicate=False):
    """convert text-index into text-label."""
    result_list = []
    ignored_tokens = self.get_ignored_tokens()
    [beg_idx, end_idx] = self.get_ignored_tokens()
    batch_size = len(text_index)
    for batch_idx in range(batch_size):
      char_list = []
      conf_list = []
      for idx in range(len(text_index[batch_idx])):
        if text_index[batch_idx][idx] in ignored_tokens:
          continue
        if int(text_index[batch_idx][idx]) == int(end_idx):
          break
        if is_remove_duplicate:
          # only for predict
          if (
            idx > 0
            and text_index[batch_idx][idx - 1]
            == text_index[batch_idx][idx]
          ):
            continue
        char_list.append(
          self.character[int(text_index[batch_idx][idx])]
        )
        if text_prob is not None:
          conf_list.append(text_prob[batch_idx][idx])
        else:
          conf_list.append(1)
      text = "".join(char_list)
      result_list.append((text, np.mean(conf_list).tolist()))
    return result_list

  def __call__(self, preds, label=None, *args, **kwargs):
    """
    text = self.decode(text)
    if label is None:
        return text
    else:
        label = self.decode(label, is_remove_duplicate=False)
        return text, label
    """
    preds_idx = preds.argmax(axis=2)
    preds_prob = preds.max(axis=2)
    text = self.decode(preds_idx, preds_prob, is_remove_duplicate=False)
    if label is None:
      return text
    label = self.decode(label, is_remove_duplicate=False)
    return text, label

  def get_ignored_tokens(self):
    beg_idx = self.get_beg_end_flag_idx("beg")
    end_idx = self.get_beg_end_flag_idx("end")
    return [beg_idx, end_idx]

  def get_beg_end_flag_idx(self, beg_or_end):
    if beg_or_end == "beg":
      idx = np.array(self.dict[self.beg_str])
    elif beg_or_end == "end":
      idx = np.array(self.dict[self.end_str])
    else:
      assert False, (
        "unsupport type %s in get_beg_end_flag_idx" % beg_or_end
      )
    return idx


class RFLLabelDecode(BaseRecLabelDecode):
  """Convert between text-label and text-index"""

  def __init__(
    self, character_dict_path=None, use_space_char=False, **kwargs
  ):
    super(RFLLabelDecode, self).__init__(
      character_dict_path, use_space_char
    )

  def add_special_char(self, dict_character):
    self.beg_str = "sos"
    self.end_str = "eos"
    dict_character = dict_character
    dict_character = [self.beg_str] + dict_character + [self.end_str]
    return dict_character

  def decode(self, text_index, text_prob=None, is_remove_duplicate=False):
    """convert text-index into text-label."""
    result_list = []
    ignored_tokens = self.get_ignored_tokens()
    [beg_idx, end_idx] = self.get_ignored_tokens()
    batch_size = len(text_index)
    for batch_idx in range(batch_size):
      char_list = []
      conf_list = []
      for idx in range(len(text_index[batch_idx])):
        if text_index[batch_idx][idx] in ignored_tokens:
          continue
        if int(text_index[batch_idx][idx]) == int(end_idx):
          break
        if is_remove_duplicate:
          # only for predict
          if (
            idx > 0
            and text_index[batch_idx][idx - 1]
            == text_index[batch_idx][idx]
          ):
            continue
        char_list.append(
          self.character[int(text_index[batch_idx][idx])]
        )
        if text_prob is not None:
          conf_list.append(text_prob[batch_idx][idx])
        else:
          conf_list.append(1)
      text = "".join(char_list)
      result_list.append((text, np.mean(conf_list).tolist()))
    return result_list

  def __call__(self, preds, label=None, *args, **kwargs):
    # if seq_outputs is not None:
    if isinstance(preds, tuple) or isinstance(preds, list):
      cnt_outputs, seq_outputs = preds
      preds_idx = seq_outputs.argmax(axis=2)
      preds_prob = seq_outputs.max(axis=2)
      text = self.decode(
        preds_idx, preds_prob, is_remove_duplicate=False
      )

      if label is None:
        return text
      label = self.decode(label, is_remove_duplicate=False)
      return text, label

    else:
      cnt_outputs = preds
      cnt_length = []
      for lens in cnt_outputs:
        length = round(np.sum(lens))
        cnt_length.append(length)
      if label is None:
        return cnt_length
      label = self.decode(label, is_remove_duplicate=False)
      length = [len(res[0]) for res in label]
      return cnt_length, length

  def get_ignored_tokens(self):
    beg_idx = self.get_beg_end_flag_idx("beg")
    end_idx = self.get_beg_end_flag_idx("end")
    return [beg_idx, end_idx]

  def get_beg_end_flag_idx(self, beg_or_end):
    if beg_or_end == "beg":
      idx = np.array(self.dict[self.beg_str])
    elif beg_or_end == "end":
      idx = np.array(self.dict[self.end_str])
    else:
      assert False, (
        "unsupport type %s in get_beg_end_flag_idx" % beg_or_end
      )
    return idx


class SRNLabelDecode(BaseRecLabelDecode):
  """Convert between text-label and text-index"""

  def __init__(
    self, character_dict_path=None, use_space_char=False, **kwargs
  ):
    super(SRNLabelDecode, self).__init__(
      character_dict_path, use_space_char
    )
    self.max_text_length = kwargs.get("max_text_length", 25)

  def __call__(self, preds, label=None, *args, **kwargs):
    pred = preds["predict"]
    char_num = len(self.character_str) + 2
    pred = np.reshape(pred, [-1, char_num])

    preds_idx = np.argmax(pred, axis=1)
    preds_prob = np.max(pred, axis=1)

    preds_idx = np.reshape(preds_idx, [-1, self.max_text_length])

    preds_prob = np.reshape(preds_prob, [-1, self.max_text_length])

    text = self.decode(preds_idx, preds_prob)

    if label is None:
      text = self.decode(
        preds_idx, preds_prob, is_remove_duplicate=False
      )
      return text
    label = self.decode(label)
    return text, label

  def decode(self, text_index, text_prob=None, is_remove_duplicate=False):
    """convert text-index into text-label."""
    result_list = []
    ignored_tokens = self.get_ignored_tokens()
    batch_size = len(text_index)

    for batch_idx in range(batch_size):
      char_list = []
      conf_list = []
      for idx in range(len(text_index[batch_idx])):
        if text_index[batch_idx][idx] in ignored_tokens:
          continue
        if is_remove_duplicate:
          # only for predict
          if (
            idx > 0
            and text_index[batch_idx][idx - 1]
            == text_index[batch_idx][idx]
          ):
            continue
        char_list.append(
          self.character[int(text_index[batch_idx][idx])]
        )
        if text_prob is not None:
          conf_list.append(text_prob[batch_idx][idx])
        else:
          conf_list.append(1)

      text = "".join(char_list)
      result_list.append((text, np.mean(conf_list).tolist()))
    return result_list

  def add_special_char(self, dict_character):
    dict_character = dict_character + [self.beg_str, self.end_str]
    return dict_character

  def get_ignored_tokens(self):
    beg_idx = self.get_beg_end_flag_idx("beg")
    end_idx = self.get_beg_end_flag_idx("end")
    return [beg_idx, end_idx]

  def get_beg_end_flag_idx(self, beg_or_end):
    if beg_or_end == "beg":
      idx = np.array(self.dict[self.beg_str])
    elif beg_or_end == "end":
      idx = np.array(self.dict[self.end_str])
    else:
      assert False, (
        "unsupport type %s in get_beg_end_flag_idx" % beg_or_end
      )
    return idx


class SARLabelDecode(BaseRecLabelDecode):
  """Convert between text-label and text-index"""

  def __init__(
    self, character_dict_path=None, use_space_char=False, **kwargs
  ):
    super(SARLabelDecode, self).__init__(
      character_dict_path, use_space_char
    )

    self.rm_symbol = kwargs.get("rm_symbol", False)

  def add_special_char(self, dict_character):
    beg_end_str = "<BOS/EOS>"
    unknown_str = "<UKN>"
    padding_str = "<PAD>"
    dict_character = dict_character + [unknown_str]
    self.unknown_idx = len(dict_character) - 1
    dict_character = dict_character + [beg_end_str]
    self.start_idx = len(dict_character) - 1
    self.end_idx = len(dict_character) - 1
    dict_character = dict_character + [padding_str]
    self.padding_idx = len(dict_character) - 1
    return dict_character

  def decode(self, text_index, text_prob=None, is_remove_duplicate=False):
    """convert text-index into text-label."""
    result_list = []
    ignored_tokens = self.get_ignored_tokens()

    batch_size = len(text_index)
    for batch_idx in range(batch_size):
      char_list = []
      conf_list = []
      for idx in range(len(text_index[batch_idx])):
        if text_index[batch_idx][idx] in ignored_tokens:
          continue
        if int(text_index[batch_idx][idx]) == int(self.end_idx):
          if text_prob is None and idx == 0:
            continue
          else:
            break
        if is_remove_duplicate:
          # only for predict
          if (
            idx > 0
            and text_index[batch_idx][idx - 1]
            == text_index[batch_idx][idx]
          ):
            continue
        char_list.append(
          self.character[int(text_index[batch_idx][idx])]
        )
        if text_prob is not None:
          conf_list.append(text_prob[batch_idx][idx])
        else:
          conf_list.append(1)
      text = "".join(char_list)
      if self.rm_symbol:
        comp = re.compile("[^A-Z^a-z^0-9^\u4e00-\u9fa5]")
        text = text.lower()
        text = comp.sub("", text)
      result_list.append((text, np.mean(conf_list).tolist()))
    return result_list

  def __call__(self, preds, label=None, *args, **kwargs):
    preds_idx = preds.argmax(axis=2)
    preds_prob = preds.max(axis=2)

    text = self.decode(preds_idx, preds_prob, is_remove_duplicate=False)

    if label is None:
      return text
    label = self.decode(label, is_remove_duplicate=False)
    return text, label

  def get_ignored_tokens(self):
    return [self.padding_idx]


class SATRNLabelDecode(BaseRecLabelDecode):
  """Convert between text-label and text-index"""

  def __init__(
    self, character_dict_path=None, use_space_char=False, **kwargs
  ):
    super(SATRNLabelDecode, self).__init__(
      character_dict_path, use_space_char
    )

    self.rm_symbol = kwargs.get("rm_symbol", False)

  def add_special_char(self, dict_character):
    beg_end_str = "<BOS/EOS>"
    unknown_str = "<UKN>"
    padding_str = "<PAD>"
    dict_character = dict_character + [unknown_str]
    self.unknown_idx = len(dict_character) - 1
    dict_character = dict_character + [beg_end_str]
    self.start_idx = len(dict_character) - 1
    self.end_idx = len(dict_character) - 1
    dict_character = dict_character + [padding_str]
    self.padding_idx = len(dict_character) - 1
    return dict_character

  def decode(self, text_index, text_prob=None, is_remove_duplicate=False):
    """convert text-index into text-label."""
    result_list = []
    ignored_tokens = self.get_ignored_tokens()

    batch_size = len(text_index)
    for batch_idx in range(batch_size):
      char_list = []
      conf_list = []
      for idx in range(len(text_index[batch_idx])):
        if text_index[batch_idx][idx] in ignored_tokens:
          continue
        if int(text_index[batch_idx][idx]) == int(self.end_idx):
          if text_prob is None and idx == 0:
            continue
          else:
            break
        if is_remove_duplicate:
          # only for predict
          if (
            idx > 0
            and text_index[batch_idx][idx - 1]
            == text_index[batch_idx][idx]
          ):
            continue
        char_list.append(
          self.character[int(text_index[batch_idx][idx])]
        )
        if text_prob is not None:
          conf_list.append(text_prob[batch_idx][idx])
        else:
          conf_list.append(1)
      text = "".join(char_list)
      if self.rm_symbol:
        comp = re.compile("[^A-Z^a-z^0-9^\u4e00-\u9fa5]")
        text = text.lower()
        text = comp.sub("", text)
      result_list.append((text, np.mean(conf_list).tolist()))
    return result_list

  def __call__(self, preds, label=None, *args, **kwargs):
    preds_idx = preds.argmax(axis=2)
    preds_prob = preds.max(axis=2)

    text = self.decode(preds_idx, preds_prob, is_remove_duplicate=False)

    if label is None:
      return text
    label = self.decode(label, is_remove_duplicate=False)
    return text, label

  def get_ignored_tokens(self):
    return [self.padding_idx]


class NRTRLabelDecode(BaseRecLabelDecode):
  """Convert between text-label and text-index"""

  def __init__(
    self, character_dict_path=None, use_space_char=True, **kwargs
  ):
    super(NRTRLabelDecode, self).__init__(
      character_dict_path, use_space_char
    )

  def __call__(self, preds, label=None, *args, **kwargs):
    if len(preds) == 2:
      preds_id = preds[0]
      preds_prob = preds[1]
      if preds_id[0][0] == 2:
        preds_idx = preds_id[:, 1:]
        preds_prob = preds_prob[:, 1:]
      else:
        preds_idx = preds_id
      text = self.decode(
        preds_idx, preds_prob, is_remove_duplicate=False
      )
      if label is None:
        return text
      label = self.decode(label[:, 1:])
    else:
      preds_idx = preds.argmax(axis=2)
      preds_prob = preds.max(axis=2)
      text = self.decode(
        preds_idx, preds_prob, is_remove_duplicate=False
      )
      if label is None:
        return text
      label = self.decode(label[:, 1:])
    return text, label

  def add_special_char(self, dict_character):
    dict_character = ["blank", "<unk>", "<s>", "</s>"] + dict_character
    return dict_character

  def decode(self, text_index, text_prob=None, is_remove_duplicate=False):
    """convert text-index into text-label."""
    result_list = []
    batch_size = len(text_index)
    for batch_idx in range(batch_size):
      char_list = []
      conf_list = []
      for idx in range(len(text_index[batch_idx])):
        try:
          char_idx = self.character[int(text_index[batch_idx][idx])]
        except Exception:
          continue
        if char_idx == "</s>":  # end
          break
        char_list.append(char_idx)
        if text_prob is not None:
          conf_list.append(text_prob[batch_idx][idx])
        else:
          conf_list.append(1)
      text = "".join(char_list)
      result_list.append((text, np.mean(conf_list).tolist()))
    return result_list
