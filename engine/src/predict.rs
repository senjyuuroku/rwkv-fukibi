// License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

//! The second protocol's questions about cards (`predict`, `after`,
//! `answer_times`) and answers that can be taken back (`answer`, `undo`).
//! Each is the fork's own function on the state the engine holds, with the
//! inputs the fork's Python gives it (`qt/aqt/rwkv_scheduler.py`).

use std::collections::HashMap;
use std::io::Write;

use anki::rwkv::AnswerTimeHistory;
use anki::rwkv::ReviewInput;
use anki::rwkv::ReviewPredictionRequest;
use anki::rwkv::ReviewStateOwned;
use anki::rwkv::RwkvRuntimeState;
use anki::rwkv::ANSWER_TIME_FEATURES;
use anyhow::bail;
use anyhow::Context;
use anyhow::Result;
use serde::Serialize;
use serde_json::json;

use crate::run::write_json_line;
use crate::run::AnswerLine;
use crate::run::Book;
use crate::run::CardInfo;
use crate::run::QueryLine;
use crate::run::Record;
use crate::run::ReviewLine;
use crate::run::Sim;
use crate::run::QUERY_BATCH;

/// The fork's batch for full predictions (`_RWKV_REVIEW_RESCHEDULE_BATCH_SIZE`):
/// each card costs five model steps and a copy of its states.
const PREDICT_BATCH: usize = 128;
/// The values of `predict`, in the order of its reply.
const PREDICT_FIELDS: &[&str] = &[
    "p_recall",
    "buttons",
    "curve_recall",
    "interval",
    "s90",
    "intervals",
    "s90s",
];
/// The values the question alone gives (`predict_current_many_from_warm_up`,
/// `engine/patches/0001`): asked for by themselves, the four answers are
/// not tried.
const CURRENT_FIELDS: &[&str] = &["curve_recall", "interval", "s90"];

/// What an answer changed, as the fork keeps it to take the answer back
/// (`RwkvReviewRollbackFrame`): the model's inputs' memory for the card
/// (`state_for_review`) and the states the answer read (`warm_up_state`).
pub(crate) struct Frame {
    /// The review's id.
    id: i64,
    card: i64,
    note: Option<i64>,
    deck: Option<i64>,
    preset: Option<i64>,
    runtime: RwkvRuntimeState,
    state: ReviewStateOwned,
    /// The card as the engine knew it before.
    previous: Option<CardInfo>,
    last_review: i64,
}

pub(crate) fn restore_card(book: &mut Book, card: i64, previous: Option<CardInfo>) {
    match previous {
        Some(previous) => book.cards.insert(card, previous),
        None => book.cards.remove(&card),
    };
}

impl Sim {
    /// The model's inputs with the states they read, for the fork's
    /// functions that take both.
    fn requests(&self, inputs: &[ReviewInput]) -> Result<Vec<ReviewPredictionRequest>> {
        inputs
            .iter()
            .map(|input| {
                Ok(ReviewPredictionRequest {
                    input: input.clone(),
                    state: self.runtime.warm_up_state(input)?,
                })
            })
            .collect()
    }

    /// `RwkvRuntime::predict_many`: all the model says about a card now.
    /// With `fields`, only those values; curve recall, interval and S90
    /// alone come from the question alone (`predict_current`).
    pub(crate) fn predict(&mut self, line: QueryLine, out: &mut dyn Write) -> Result<()> {
        self.flush()?;
        let fields = line.fields.clone();
        if let Some(fields) = &fields {
            if let Some(unknown) = fields
                .iter()
                .find(|field| !PREDICT_FIELDS.contains(&field.as_str()))
            {
                bail!("unknown field {unknown:?}; one of {PREDICT_FIELDS:?}");
            }
            if fields
                .iter()
                .all(|field| CURRENT_FIELDS.contains(&field.as_str()))
            {
                return self.predict_current(line, fields, out);
            }
        }
        let defaults = self.defaults(&line)?;
        let t = line.t;
        let built = self.build(line.cards, t, &defaults)?;
        let mut outputs = Vec::with_capacity(built.inputs.len());
        for batch in built.inputs.chunks(PREDICT_BATCH) {
            let requests = self.requests(batch)?;
            outputs.extend(self.runtime.predict_many(requests)?);
        }
        self.queries += outputs.len() as u64;
        let finite = |value: f32| value.is_finite().then_some(f64::from(value));
        let asked = |name: &str| {
            fields
                .as_ref()
                .is_none_or(|wanted| wanted.iter().any(|f| f == name))
        };
        #[derive(Serialize)]
        struct PredictReply {
            op: &'static str,
            t: i64,
            cards: Vec<i64>,
            #[serde(skip_serializing_if = "Option::is_none")]
            p_recall: Option<Vec<Option<f64>>>,
            #[serde(skip_serializing_if = "Option::is_none")]
            curve_recall: Option<Vec<Option<f64>>>,
            #[serde(skip_serializing_if = "Option::is_none")]
            buttons: Option<Vec<Option<[f64; 4]>>>,
            #[serde(skip_serializing_if = "Option::is_none")]
            interval: Option<Vec<Option<u32>>>,
            #[serde(skip_serializing_if = "Option::is_none")]
            s90: Option<Vec<Option<f64>>>,
            #[serde(skip_serializing_if = "Option::is_none")]
            intervals: Option<Vec<Option<[Option<f64>; 4]>>>,
            #[serde(skip_serializing_if = "Option::is_none")]
            s90s: Option<Vec<Option<[Option<f64>; 4]>>>,
            #[serde(skip_serializing_if = "Option::is_none")]
            placed: Option<Vec<bool>>,
        }
        let p_recall = asked("p_recall").then(|| {
            built
                .slots
                .iter()
                .map(|slot| slot.and_then(|s| finite(outputs[s].retrievability)))
                .collect()
        });
        let curve_recall = asked("curve_recall").then(|| {
            built
                .slots
                .iter()
                .map(|slot| slot.and_then(|s| outputs[s].curve_retrievability.and_then(finite)))
                .collect()
        });
        let buttons = asked("buttons").then(|| {
            built
                .slots
                .iter()
                .map(|slot| slot.map(|s| outputs[s].button_probabilities.map(f64::from)))
                .collect()
        });
        let interval = asked("interval").then(|| {
            built
                .slots
                .iter()
                .map(|slot| slot.and_then(|s| outputs[s].current_interval))
                .collect()
        });
        let s90 = asked("s90").then(|| {
            built
                .slots
                .iter()
                .map(|slot| slot.and_then(|s| outputs[s].current_s90.and_then(finite)))
                .collect()
        });
        let intervals = asked("intervals").then(|| {
            built
                .slots
                .iter()
                .map(|slot| slot.map(|s| outputs[s].intervals.map(|days| days.and_then(finite))))
                .collect()
        });
        let s90s = asked("s90s").then(|| {
            built
                .slots
                .iter()
                .map(|slot| slot.map(|s| outputs[s].s90s.map(|days| days.and_then(finite))))
                .collect()
        });
        let reply = PredictReply {
            op: "predict",
            t,
            cards: built.card_ids(),
            p_recall,
            curve_recall,
            buttons,
            interval,
            s90,
            intervals,
            s90s,
            placed: fields.as_ref().map(|_| placed(&built.slots)),
        };
        write_json_line(out, &reply)
    }

    /// Curve recall, interval and S90 now, from the question alone: the
    /// fork's `predict_current_many_from_warm_up` (`engine/patches/0001`),
    /// which gives the numbers `predict_many` gives for them without trying
    /// the four answers and without copying the states.
    fn predict_current(
        &mut self,
        line: QueryLine,
        fields: &[String],
        out: &mut dyn Write,
    ) -> Result<()> {
        let defaults = self.defaults(&line)?;
        let t = line.t;
        let built = self.build(line.cards, t, &defaults)?;
        let mut outputs = Vec::new();
        if !fields.is_empty() {
            outputs.reserve(built.inputs.len());
            for batch in built.inputs.chunks(QUERY_BATCH) {
                outputs.extend(self.runtime.predict_current_many_from_warm_up(batch)?);
            }
            self.queries += outputs.len() as u64;
        }
        let finite = |value: f32| value.is_finite().then_some(f64::from(value));
        let asked = |name: &str| fields.iter().any(|field| field == name);
        #[derive(Serialize)]
        struct CurrentReply {
            op: &'static str,
            t: i64,
            cards: Vec<i64>,
            #[serde(skip_serializing_if = "Option::is_none")]
            curve_recall: Option<Vec<Option<f64>>>,
            #[serde(skip_serializing_if = "Option::is_none")]
            interval: Option<Vec<Option<u32>>>,
            #[serde(skip_serializing_if = "Option::is_none")]
            s90: Option<Vec<Option<f64>>>,
            placed: Vec<bool>,
        }
        let curve_recall = asked("curve_recall").then(|| {
            built
                .slots
                .iter()
                .map(|slot| slot.and_then(|s| outputs[s].0.and_then(finite)))
                .collect()
        });
        let interval = asked("interval").then(|| {
            built
                .slots
                .iter()
                .map(|slot| slot.and_then(|s| outputs[s].1))
                .collect()
        });
        let s90 = asked("s90").then(|| {
            built
                .slots
                .iter()
                .map(|slot| slot.and_then(|s| outputs[s].2.and_then(finite)))
                .collect()
        });
        let reply = CurrentReply {
            op: "predict",
            t,
            cards: built.card_ids(),
            curve_recall,
            interval,
            s90,
            placed: placed(&built.slots),
        };
        write_json_line(out, &reply)
    }

    /// `predict_retrievability_many_after_reviews_from_warm_up`: a card's
    /// recall after each of the four answers, some seconds later.
    pub(crate) fn after(&mut self, line: QueryLine) -> Result<serde_json::Value> {
        self.flush()?;
        let defaults = self.defaults(&line)?;
        let t = line.t;
        let offsets = line.offsets.clone().unwrap_or_else(|| vec![0, 600]);
        let built = self.build(line.cards, t, &defaults)?;
        let mut rows: Vec<Vec<Vec<Option<f32>>>> = Vec::with_capacity(built.inputs.len());
        for input in &built.inputs {
            // As the fork's Card Info: the question's own inputs with an
            // answer and no answer time; a new card's age stays with the
            // question (`_rwkv_state_update_input`).
            let answers: Vec<ReviewInput> = (1..=4u8)
                .map(|ease| {
                    let mut answer = input.clone();
                    answer.is_query = false;
                    answer.ease = Some(ease);
                    answer.duration_millis = None;
                    if answer.card_type == Some(0) {
                        answer.current_elapsed_days = Some(-1);
                        answer.current_elapsed_seconds = Some(-1);
                    }
                    answer
                })
                .collect();
            let queries: Vec<ReviewInput> = offsets
                .iter()
                .map(|&seconds| {
                    let mut query = input.clone();
                    query.current_elapsed_days = Some(0);
                    query.current_elapsed_seconds = Some(seconds);
                    query
                })
                .collect();
            let recalls = self
                .runtime
                .predict_retrievability_many_after_reviews_from_warm_up(answers, queries)?;
            self.queries += (4 * offsets.len()) as u64;
            rows.push(
                recalls
                    .into_iter()
                    .map(|row| {
                        row.into_iter()
                            .map(|p| p.is_finite().then_some(p))
                            .collect()
                    })
                    .collect(),
            );
        }
        Ok(json!({
            "op": "after",
            "t": t,
            "cards": built.card_ids(),
            "offsets": offsets,
            "p_recall": built.column(&rows),
        }))
    }

    fn time_history(&mut self) -> Result<()> {
        if !self.runtime.has_answer_time_head() {
            bail!("the model has no answer-time head (the fork's sm92 has one: --time-head)");
        }
        let Some(times) = self.times.as_ref() else {
            bail!("the model has no answer-time head");
        };
        if !self.times_complete {
            bail!(
                "the engine did not see the answer times of all {} reviews: send \"answer_history\"",
                self.reviews
            );
        }
        if self.time_history.is_none() {
            let mut history = AnswerTimeHistory::new();
            for &(card, rating, duration) in times {
                history.push(card, rating as i64, duration as i64);
            }
            self.time_history = Some(history);
        }
        Ok(())
    }

    /// `RwkvRuntime::predict_answer_times`, with the history features the
    /// fork's backend makes (`rwkv_answer_time_history_features`).
    pub(crate) fn answer_times(&mut self, line: QueryLine) -> Result<serde_json::Value> {
        self.flush()?;
        self.time_history()?;
        let defaults = self.defaults(&line)?;
        let t = line.t;
        let built = self.build(line.cards, t, &defaults)?;
        let mut outputs = Vec::with_capacity(built.inputs.len());
        for batch in built.inputs.chunks(PREDICT_BATCH) {
            let requests = self.requests(batch)?;
            let history = self.time_history.as_ref().expect("made above");
            // Elapsed days 0: the runtime sets the query's own.
            let features: Vec<[f32; ANSWER_TIME_FEATURES]> = batch
                .iter()
                .map(|input| history.features(input.card_id, 0))
                .collect();
            outputs.extend(self.runtime.predict_answer_times(requests, features)?);
        }
        let seconds: Vec<Option<[f32; 4]>> = outputs
            .iter()
            .map(|output| {
                output
                    .as_ref()
                    .map(|times| std::array::from_fn(|grade| times.median_seconds(grade)))
            })
            .collect();
        let fast: Vec<Option<[f32; 4]>> = outputs
            .iter()
            .map(|output| {
                output
                    .as_ref()
                    .map(|times| std::array::from_fn(|grade| times.fast_probability(grade)))
            })
            .collect();
        let expected: Vec<Option<f32>> = outputs
            .iter()
            .map(|output| output.as_ref().map(|times| times.mixed_median_seconds()))
            .collect();
        let buttons: Vec<Option<[f32; 4]>> = outputs
            .iter()
            .map(|output| output.as_ref().map(|times| times.button_probabilities))
            .collect();
        let flat = |column: Vec<Option<Option<[f32; 4]>>>| -> Vec<Option<[f32; 4]>> {
            column.into_iter().map(Option::flatten).collect()
        };
        Ok(json!({
            "op": "answer_times",
            "t": t,
            "cards": built.card_ids(),
            "seconds": flat(built.column(&seconds)),
            "fast": flat(built.column(&fast)),
            "expected": built.column(&expected).into_iter().map(Option::flatten).collect::<Vec<_>>(),
            "buttons": flat(built.column(&buttons)),
        }))
    }

    /// The fork's backend call `rwkv_answer_time_history_features`: the 26
    /// history features of each card after every review, with the elapsed
    /// days left at 0 (`predict_answer_times` sets the question's own).
    pub(crate) fn answer_time_features(&mut self, cards: Vec<i64>) -> Result<serde_json::Value> {
        self.flush()?;
        self.time_history()?;
        let history = self.time_history.as_ref().expect("made above");
        let features: Vec<Vec<f32>> = cards
            .iter()
            .map(|card| history.features(*card, 0).to_vec())
            .collect();
        Ok(json!({
            "op": "answer_time_features",
            "cards": cards,
            "features": features,
            "reviews": history.reviews(),
        }))
    }

    /// Card, rating and answer time of every review the engine has, for an
    /// engine whose state came from a file without them.
    pub(crate) fn answer_history(
        &mut self,
        history: Vec<(i64, i64, i64)>,
    ) -> Result<serde_json::Value> {
        self.flush()?;
        if self.times.is_none() {
            bail!("the model has no answer-time head");
        }
        if history.len() as u64 != self.reviews {
            bail!(
                "the engine has {} reviews, the history given has {}",
                self.reviews,
                history.len()
            );
        }
        self.times = Some(
            history
                .into_iter()
                .map(|(card, rating, duration)| {
                    (
                        card,
                        rating.clamp(0, 255) as u8,
                        duration.clamp(0, i32::MAX as i64) as i32,
                    )
                })
                .collect(),
        );
        self.times_complete = true;
        self.time_history = None;
        if let Some(store) = self.store.as_mut() {
            store.times_saved = 0;
        }
        Ok(json!({"op": "answer_history", "reviews": self.reviews}))
    }

    /// The fork's replays: `warm_up_reviews` with or without the prediction
    /// before each answer, `warm_up_reviews_post`, `warm_up_reviews_query`.
    fn apply(
        &mut self,
        inputs: Vec<ReviewInput>,
        queries: Vec<ReviewInput>,
        record: Record,
    ) -> Result<Vec<(usize, f32)>> {
        Ok(match record {
            Record::None => self.runtime.warm_up_reviews(inputs, false)?,
            Record::Before => self.runtime.warm_up_reviews(inputs, true)?,
            Record::After => self.runtime.warm_up_reviews_post(inputs)?,
            Record::QueryBefore | Record::QueryAfter => self.runtime.warm_up_reviews_query(
                inputs,
                queries,
                record == Record::QueryAfter,
            )?,
        })
    }

    /// Adds answers. With `undo` each can be taken back, in reverse order,
    /// until something else changes the state.
    pub(crate) fn answer(&mut self, line: AnswerLine) -> Result<serde_json::Value> {
        self.flush()?;
        if self.memorised.is_some() {
            bail!("between memorised_begin and memorised_end only review lines are taken");
        }
        let record = line.record;
        let count = line.reviews.len();
        let mut ids: Vec<i64> = Vec::with_capacity(count);
        let mut p_recall: Vec<Option<f32>> = vec![None; count];
        if line.undo && self.max_frames > 0 {
            let mut prepared: Vec<(i64, ReviewInput, Option<ReviewInput>, Option<CardInfo>)> =
                Vec::with_capacity(count);
            for (index, review) in line.reviews.iter().enumerate() {
                let id = review.id.unwrap_or(review.t);
                let made = self.book.review_input(review).and_then(|(input, previous)| {
                    match replay_query(&input, review, record) {
                        Ok(query) => Ok((id, input, query, previous)),
                        Err(err) => {
                            restore_card(&mut self.book, input.card_id, previous);
                            Err(err)
                        }
                    }
                });
                match made {
                    Ok(item) => prepared.push(item),
                    Err(err) => {
                        for (_, input, _, previous) in prepared.into_iter().rev() {
                            restore_card(&mut self.book, input.card_id, previous);
                        }
                        return Err(err.context(format!("review {} of {count}", index + 1)));
                    }
                }
            }
            for (index, (id, input, query, previous)) in prepared.iter().enumerate() {
                match self.answer_one(*id, input, query.clone(), *previous, record) {
                    Ok(recall) => p_recall[index] = recall,
                    Err(err) => {
                        for (_, rem_input, _, rem_prev) in prepared[index..].iter().rev() {
                            restore_card(&mut self.book, rem_input.card_id, *rem_prev);
                        }
                        return Err(err.context(format!("review {} of {count}", index + 1)));
                    }
                }
                ids.push(*id);
            }
        } else {
            let mut inputs = Vec::with_capacity(count);
            let mut queries = Vec::new();
            let mut before: Vec<(i64, Option<CardInfo>)> = Vec::with_capacity(count);
            let mut failed = None;
            let mut meta: Vec<(i64, Option<u8>, Option<i64>)> = Vec::with_capacity(count);
            for (index, review) in line.reviews.iter().enumerate() {
                let made = self.book.review_input(review).and_then(|(input, previous)| {
                    before.push((input.card_id, previous));
                    if let Some(query) = replay_query(&input, review, record)? {
                        queries.push(query);
                    }
                    Ok(input)
                });
                match made {
                    Ok(input) => {
                        meta.push((input.card_id, input.ease, input.duration_millis));
                        inputs.push(input);
                    }
                    Err(err) => {
                        failed = Some(err.context(format!("review {} of {count}", index + 1)));
                        break;
                    }
                }
            }
            let applied = match failed {
                Some(err) => Err(err),
                None => self.apply(inputs, queries, record),
            };
            let recorded = match applied {
                Ok(recorded) => recorded,
                Err(err) => {
                    // nothing was added: the cards as they were known
                    for (card, previous) in before.into_iter().rev() {
                        restore_card(&mut self.book, card, previous);
                    }
                    return Err(err);
                }
            };
            self.frames.clear();
            for (index, recall) in recorded {
                p_recall[index] = recall.is_finite().then_some(recall);
            }
            for ((card_id, ease, duration_millis), review) in meta.into_iter().zip(&line.reviews) {
                let id = review.id.unwrap_or(review.t);
                self.note_review_fields(card_id, ease, duration_millis, id);
                ids.push(id);
            }
            if count >= 1_024 {
                crate::collect_memory();
            }
        }
        let mut reply = json!({"op": "answer", "ids": ids, "frames": self.frames.len()});
        if record != Record::None {
            reply["p_recall"] = json!(p_recall);
        }
        Ok(reply)
    }

    /// Adds one review and keeps what it changed.
    pub(crate) fn answer_one(
        &mut self,
        id: i64,
        input: &ReviewInput,
        query: Option<ReviewInput>,
        previous: Option<CardInfo>,
        record: Record,
    ) -> Result<Option<f32>> {
        let frame = Frame {
            id,
            card: input.card_id,
            note: input.note_id,
            deck: input.deck_id,
            preset: input.preset_id,
            runtime: self.runtime.state_for_review(
                input.card_id,
                input.note_id,
                input.deck_id,
                input.preset_id,
            ),
            state: self.runtime.warm_up_state(input)?,
            previous,
            last_review: self.last_review,
        };
        let recorded = self.apply(vec![input.clone()], query.into_iter().collect(), record)?;
        self.note_review(input, id);
        if self.max_frames > 0 {
            self.frames.push_back(frame);
            while self.frames.len() > self.max_frames {
                self.frames.pop_front();
            }
        }
        Ok(recorded
            .first()
            .map(|(_, recall)| *recall)
            .filter(|recall| recall.is_finite()))
    }

    /// Takes back the last answers given with `answer`, as the fork's
    /// `answer_undone` does: `restore_state` and `restore_warm_up_state`.
    pub(crate) fn undo(
        &mut self,
        ids: Option<Vec<i64>>,
        count: Option<usize>,
    ) -> Result<serde_json::Value> {
        self.flush()?;
        let count = match (&ids, count) {
            (Some(ids), _) => ids.len(),
            (None, Some(count)) => count,
            (None, None) => 1,
        };
        if count > self.frames.len() {
            bail!(
                "cannot take back {count}: the engine kept {} of the answers given",
                self.frames.len()
            );
        }
        if let Some(ids) = &ids {
            let mut last: HashMap<i64, usize> = HashMap::new();
            for frame in self.frames.iter().rev().take(count) {
                *last.entry(frame.id).or_default() += 1;
            }
            for id in ids {
                match last.get_mut(id) {
                    Some(left) if *left > 0 => *left -= 1,
                    _ => bail!("review {id} is not among the last {count} answers given"),
                }
            }
        }
        let mut undone = Vec::with_capacity(count);
        for _ in 0..count {
            let frame = self.frames.pop_back().expect("counted above");
            self.runtime.restore_state(&frame.runtime)?;
            self.runtime.restore_warm_up_state(
                frame.card,
                frame.note,
                frame.deck,
                frame.preset,
                frame.state,
            )?;
            restore_card(&mut self.book, frame.card, frame.previous);
            self.dirty_cards.insert(frame.card);
            self.reviews -= 1;
            self.last_review = frame.last_review;
            if let Some(times) = self.times.as_mut() {
                times.pop();
            }
            undone.push(frame.id);
        }
        // made again from what is left when it is next asked for
        self.time_history = None;
        if let (Some(store), Some(times)) = (self.store.as_mut(), self.times.as_ref()) {
            store.times_saved = store.times_saved.min(times.len());
        }
        Ok(json!({
            "op": "undo",
            "undone": undone,
            "frames": self.frames.len(),
            "reviews": self.reviews,
        }))
    }

    /// `RwkvRuntime::forecast_history_predictions`: what the model predicted
    /// before each of the given reviews, replayed apart from the state held.
    pub(crate) fn history_predictions(
        &mut self,
        reviews: Vec<ReviewLine>,
        out: &mut dyn Write,
    ) -> Result<serde_json::Value> {
        let mut book = Book {
            day0: self.book.day0,
            deck_presets: self.book.deck_presets.clone(),
            default_preset: self.book.default_preset,
            cards: HashMap::new(),
        };
        let mut inputs = Vec::with_capacity(reviews.len());
        let mut ids = Vec::with_capacity(reviews.len());
        for (index, review) in reviews.iter().enumerate() {
            let (input, _) = book
                .review_input(review)
                .with_context(|| format!("review {} of {}", index + 1, reviews.len()))?;
            inputs.push(input);
            ids.push(review.id.unwrap_or(review.t));
        }
        let cancel = self.cancel.clone();
        let mut progress = Sim::progress(&cancel, out, "history_predictions");
        let recorded = self
            .runtime
            .forecast_history_predictions(inputs, &mut progress)?;
        crate::collect_memory();
        let mut p_recall: Vec<Option<f32>> = vec![None; ids.len()];
        for (index, recall) in recorded {
            p_recall[index] = recall.is_finite().then_some(recall);
        }
        Ok(json!({"op": "history_predictions", "ids": ids, "p_recall": p_recall}))
    }
}

/// For each card asked about, whether the engine could place it.
fn placed(slots: &[Option<usize>]) -> Vec<bool> {
    slots.iter().map(Option::is_some).collect()
}

/// The question that goes with a replayed review: the review's own card, the
/// time inputs given.
fn replay_query(
    input: &ReviewInput,
    review: &ReviewLine,
    record: Record,
) -> Result<Option<ReviewInput>> {
    if !matches!(record, Record::QueryBefore | Record::QueryAfter) {
        return Ok(None);
    }
    let Some(given) = &review.query else {
        bail!("with this \"record\" every review needs \"query\"");
    };
    let mut query = input.clone();
    query.is_query = true;
    query.ease = None;
    query.duration_millis = None;
    query.day_offset = given.day.or(input.day_offset);
    query.current_elapsed_days = given.elapsed_days;
    query.current_elapsed_seconds = given.elapsed_seconds;
    Ok(Some(query))
}
